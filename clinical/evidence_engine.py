"""Offline versioned evidence retrieval. No clinical inference or live fetching."""
from dataclasses import dataclass
from datetime import date, datetime, timezone
from collections import Counter
from hashlib import sha256
from math import log
from urllib.parse import urlparse
import json
import re

from .passages import Passage, split_passages

TRUSTED_HOSTS = frozenset({"clinicalinfo.hiv.gov", "hivinfo.nih.gov", "accessdata.fda.gov", "fda.gov", "www.fda.gov"})
TOKEN = re.compile(r"[a-z0-9]+")
# Words too common to help ranking; also ignored in queries.
STOPWORDS = frozenset({"a", "an", "and", "are", "as", "at", "be", "by", "for", "from", "in",
                       "is", "it", "of", "on", "or", "that", "the", "to", "was", "with"})
BM25_K1 = 1.5   # how quickly repeated occurrences of a term stop adding score
BM25_B = 0.75   # how strongly long passages are penalised

def tokenize(text: str) -> list[str]:
    return [t for t in TOKEN.findall(text.lower()) if t not in STOPWORDS]

class EvidenceError(ValueError):
    pass

@dataclass(frozen=True)
class EvidenceDocument:
    document_id: str
    title: str
    url: str
    version: str
    published_on: date
    retrieved_at: datetime
    content: str
    sha256_digest: str

    @classmethod
    def from_record(cls, record: dict):
        required = {"document_id", "title", "url", "version", "published_on", "retrieved_at", "content", "sha256_digest"}
        if set(record) != required:
            raise EvidenceError("Unexpected evidence record fields")
        parsed = urlparse(record["url"])
        if (parsed.scheme != "https" or parsed.hostname not in TRUSTED_HOSTS or
                parsed.username or parsed.password or parsed.port or parsed.query or parsed.fragment):
            raise EvidenceError("Untrusted source URL")
        for key in ("document_id", "title", "version", "content"):
            if not isinstance(record[key], str) or not record[key].strip():
                raise EvidenceError(f"Invalid {key}")
        try:
            published = date.fromisoformat(record["published_on"])
            retrieved = datetime.fromisoformat(record["retrieved_at"].replace("Z", "+00:00"))
        except (ValueError, TypeError) as exc:
            raise EvidenceError("Invalid date") from exc
        if retrieved.tzinfo is None or retrieved.utcoffset() is None or published > retrieved.date():
            raise EvidenceError("Invalid date chronology or timezone")
        digest = sha256(record["content"].encode("utf-8")).hexdigest()
        if digest != record["sha256_digest"]:
            raise EvidenceError("Content integrity check failed")
        return cls(record["document_id"], record["title"], record["url"], record["version"],
                   published, retrieved, record["content"], digest)

@dataclass(frozen=True)
class EvidenceHit:
    document_id: str
    title: str
    url: str
    version: str
    published_on: str
    retrieved_at: str
    sha256_digest: str
    excerpt: str
    score: float
    passage_id: str = ""
    heading_path: tuple[str, ...] = ()

    @property
    def citation_id(self) -> str:
        """The identifier claims cite: the passage when known, else the document."""
        return self.passage_id or self.document_id

class LocalEvidenceIndex:
    """Search passages of locally supplied snapshots, rejecting stale evidence."""
    def __init__(self, documents: list[EvidenceDocument], max_age_days: int = 180):
        if max_age_days < 0 or len({d.document_id for d in documents}) != len(documents):
            raise EvidenceError("Invalid max age or duplicate document IDs")
        self.documents = tuple(documents)
        self.max_age_days = max_age_days
        self.passages = {d.document_id: split_passages(d.document_id, d.content) for d in self.documents}
        # BM25 statistics over every indexed passage. The heading path is searchable text.
        self._terms: dict[str, Counter] = {}
        document_frequency: Counter = Counter()
        for passage in (p for ps in self.passages.values() for p in ps):
            terms = Counter(tokenize(" ".join(passage.heading_path) + " " + passage.text))
            self._terms[passage.passage_id] = terms
            document_frequency.update(terms.keys())
        total = len(self._terms)
        self._avg_length = (sum(sum(t.values()) for t in self._terms.values()) / total) if total else 0.0
        self._idf = {term: log(1 + (total - df + 0.5) / (df + 0.5))
                     for term, df in document_frequency.items()}

    def _bm25(self, query_terms: set[str], passage_id: str) -> float:
        terms = self._terms[passage_id]
        length = sum(terms.values())
        score = 0.0
        for term in query_terms:
            frequency = terms.get(term, 0)
            if frequency:
                norm = BM25_K1 * (1 - BM25_B + BM25_B * length / self._avg_length)
                score += self._idf[term] * frequency * (BM25_K1 + 1) / (frequency + norm)
        return score

    @classmethod
    def from_json(cls, path: str, max_age_days: int = 180):
        with open(path, encoding="utf-8") as stream:
            records = json.load(stream)
        if not isinstance(records, list):
            raise EvidenceError("Expected JSON array")
        return cls([EvidenceDocument.from_record(r) for r in records], max_age_days)

    def search(self, query: str, *, as_of: date | None = None, limit: int = 5) -> list[EvidenceHit]:
        """Rank passages with BM25; one document may return several passages.

        Only passages sharing at least one query term are returned, so an unrelated
        query still returns nothing and the pipeline abstains.
        """
        if limit < 1:
            raise EvidenceError("limit must be positive")
        as_of = as_of or datetime.now(timezone.utc).date()
        terms = set(tokenize(query))
        if not terms:
            return []
        ranked: list[tuple[float, EvidenceDocument, Passage]] = []
        for doc in self.documents:
            age = (as_of - doc.retrieved_at.date()).days
            if not 0 <= age <= self.max_age_days or doc.published_on > as_of:
                continue
            for passage in self.passages[doc.document_id]:
                score = self._bm25(terms, passage.passage_id)
                if score > 0:
                    ranked.append((score, doc, passage))
        ranked.sort(key=lambda r: (-r[0], r[1].document_id, r[2].ordinal))
        return [EvidenceHit(doc.document_id, doc.title, doc.url, doc.version,
                            doc.published_on.isoformat(), doc.retrieved_at.isoformat(),
                            doc.sha256_digest, passage.text, round(score, 4),
                            passage.passage_id, passage.heading_path)
                for score, doc, passage in ranked[:limit]]
