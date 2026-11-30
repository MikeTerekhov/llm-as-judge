"""Build evidence-search queries from a synthetic case's fields.

Rules depend on which fields are present (and HBV status), never on lab-value
cut-offs, so no clinical thresholds are encoded here. Each query names a topic so a
reviewer can see why a passage was retrieved. Retrieval only: nothing here selects,
ranks or recommends treatment.
"""
from dataclasses import dataclass
from datetime import date
import re

from .evidence_engine import EvidenceHit, LocalEvidenceIndex
from .models import ClinicalCase

MAX_MEDICATIONS = 5
MEDICATION_TERM = re.compile(r"[A-Za-z0-9][A-Za-z0-9 \-/]{0,59}")

@dataclass(frozen=True)
class TopicQuery:
    topic: str
    query: str
    reason: str

def _medication_name(raw: str) -> str | None:
    """Keep a short, plain medication name; anything else is not used as a query."""
    match = MEDICATION_TERM.fullmatch(raw.strip())
    return match.group(0).strip() if match else None

def build_queries(case: ClinicalCase) -> tuple[TopicQuery, ...]:
    queries: list[TopicQuery] = []
    if case.hiv_rna_copies_ml is not None:
        queries.append(TopicQuery("viral-load", "HIV RNA viral load monitoring virologic failure",
                                  "HIV RNA result provided"))
    if case.cd4_cells_mm3 is not None:
        queries.append(TopicQuery("cd4", "CD4 count monitoring opportunistic infection prophylaxis",
                                  "CD4 count provided"))
    if case.egfr_ml_min_173m2 is not None:
        queries.append(TopicQuery("renal", "renal function eGFR creatinine clearance dose adjustment",
                                  "eGFR provided"))
    if case.hbv_status == "positive":
        queries.append(TopicQuery("hbv", "hepatitis B HBV coinfection",
                                  "HBV status positive"))
    elif case.hbv_status == "negative":
        queries.append(TopicQuery("hbv", "hepatitis B HBV screening vaccination",
                                  "HBV status negative"))
    if case.resistance_history:
        queries.append(TopicQuery("resistance", "drug resistance testing genotypic resistance mutations",
                                  "resistance history provided"))
    seen: set[str] = set()
    for raw in case.current_medications:
        name = _medication_name(raw)
        if not name or name.lower() in seen or len(seen) >= MAX_MEDICATIONS:
            continue
        seen.add(name.lower())
        queries.append(TopicQuery(f"interactions:{name.lower()}", f"{name} drug interactions",
                                  "listed medication"))
    return tuple(queries)

def retrieve_for_case(index: LocalEvidenceIndex, queries: tuple[TopicQuery, ...], *,
                      as_of: date | None = None, per_topic: int = 3,
                      limit: int = 8) -> tuple[EvidenceHit, ...]:
    """Search each topic separately and interleave the results.

    BM25 scores from different queries are not comparable, so results are taken in
    turns (each topic's best, then each topic's second best, ...) rather than merged by
    score. A passage found by several topics appears once.
    """
    if per_topic < 1 or limit < 1:
        raise ValueError("per_topic and limit must be positive")
    per_query = [index.search(q.query, as_of=as_of, limit=per_topic) for q in queries]
    hits: list[EvidenceHit] = []
    seen: set[str] = set()
    for rank in range(per_topic):
        for results in per_query:
            if rank < len(results) and results[rank].citation_id not in seen:
                seen.add(results[rank].citation_id)
                hits.append(results[rank])
                if len(hits) == limit:
                    return tuple(hits)
    return tuple(hits)
