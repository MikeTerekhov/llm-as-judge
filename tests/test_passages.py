import hashlib
import unittest
from datetime import date

from clinical.assessment import Claim
from clinical.claim_judge import JudgeStatus, judge_claim
from clinical.evidence_engine import EvidenceDocument, LocalEvidenceIndex
from clinical.passages import slugify, split_passages
from clinical.structured_html import extract_structured_text

GUIDE = """# Synthetic Guideline

## Laboratory Testing

### Viral Load Monitoring

Synthetic beacons should be checked every three months.

Checks may extend to every six months after two stable results.

### Resistance Testing

Synthetic resistance checks are run before switching modules.

[TABLE]
| Module | Interval
| Alpha | 3 months
| Beta | 6 months
[/TABLE]

## Laboratory Testing

Repeated heading text for slug numbering.
"""

def document(content=GUIDE, document_id="SYN-GUIDE"):
    return EvidenceDocument.from_record(dict(
        document_id=document_id, title="Synthetic guideline",
        url="https://clinicalinfo.hiv.gov/en/guidelines", version="test",
        published_on="2026-10-01", retrieved_at="2026-11-01T00:00:00Z", content=content,
        sha256_digest=hashlib.sha256(content.encode()).hexdigest()))

class SplitTests(unittest.TestCase):
    def setUp(self):
        self.passages = split_passages("SYN-GUIDE", GUIDE)
        self.by_id = {p.passage_id: p for p in self.passages}

    def test_headings_start_passages_and_build_paths(self):
        viral = self.by_id["SYN-GUIDE#viral-load-monitoring-01"]
        self.assertEqual(viral.heading_path,
                         ("Synthetic Guideline", "Laboratory Testing", "Viral Load Monitoring"))
        self.assertIn("three months", viral.text)
        self.assertIn("six months", viral.text)  # short paragraphs are grouped
        self.assertNotIn("resistance", viral.text.lower())

    def test_sibling_heading_replaces_previous(self):
        resistance = self.by_id["SYN-GUIDE#resistance-testing-01"]
        self.assertEqual(resistance.heading_path[-2:], ("Laboratory Testing", "Resistance Testing"))

    def test_tables_are_whole_separate_passages(self):
        tables = [p for p in self.passages if p.text.startswith("[TABLE]")]
        self.assertEqual(len(tables), 1)
        self.assertTrue(tables[0].text.endswith("[/TABLE]"))
        self.assertIn("| Beta | 6 months", tables[0].text)
        self.assertEqual(tables[0].passage_id, "SYN-GUIDE#resistance-testing-02")

    def test_repeated_headings_get_distinct_ids(self):
        self.assertIn("SYN-GUIDE#laboratory-testing-01", self.by_id)
        self.assertEqual(self.by_id["SYN-GUIDE#laboratory-testing-01"].heading_path,
                         ("Synthetic Guideline", "Laboratory Testing"))
        self.assertEqual(len(self.by_id), len(self.passages))

    def test_deterministic_with_checksums_and_order(self):
        again = split_passages("SYN-GUIDE", GUIDE)
        self.assertEqual(again, self.passages)
        self.assertEqual([p.ordinal for p in self.passages], list(range(len(self.passages))))
        for p in self.passages:
            self.assertEqual(p.sha256_digest, hashlib.sha256(p.text.encode()).hexdigest())

    def test_plain_text_without_headings(self):
        passages = split_passages("DOC", "First paragraph.\n\nSecond paragraph.")
        self.assertEqual([p.passage_id for p in passages], ["DOC#body-01"])
        self.assertEqual(passages[0].heading_path, ())

    def test_size_limits(self):
        sentence = "The synthetic module reports a stable reading. "
        long_paragraph = sentence * 120  # 840 words
        passages = split_passages("DOC", long_paragraph + "\n\n" + "Short closing note.",
                                  target_words=150, max_words=400)
        self.assertTrue(all(len(p.text.split()) <= 400 for p in passages))
        self.assertEqual(" ".join(" ".join(p.text.split()) for p in passages).split(),
                         (long_paragraph + " Short closing note.").split())
        runaway = split_passages("DOC", "word " * 900, max_words=400)
        self.assertEqual([len(p.text.split()) for p in runaway], [400, 400, 100])
        grouped = split_passages("DOC", "\n\n".join(["one two three four five"] * 10),
                                 target_words=20, max_words=40)
        self.assertEqual([len(p.text.split()) for p in grouped], [20, 20, 10])

    def test_invalid_sizes(self):
        for target, maximum in ((0, 10), (20, 10)):
            with self.assertRaises(ValueError):
                split_passages("DOC", "text", target_words=target, max_words=maximum)

    def test_slugify(self):
        self.assertEqual(slugify("Viral Load (HIV RNA) Monitoring"), "viral-load-hiv-rna-monitoring")
        self.assertEqual(slugify("!!!"), "section")
        self.assertLessEqual(len(slugify("x" * 100)), 40)

    def test_works_on_ingested_html(self):
        html = ("<h2>Monitoring</h2><p>Check every three months.</p>"
                "<table><tr><td>A</td><td>3</td></tr></table><h2>Testing</h2><p>Test once.</p>")
        passages = split_passages("DOC", extract_structured_text(html))
        self.assertEqual([p.heading_path for p in passages],
                         [("Monitoring",), ("Monitoring",), ("Testing",)])
        self.assertTrue(passages[1].text.startswith("[TABLE]"))

class PassageSearchTests(unittest.TestCase):
    def setUp(self):
        self.index = LocalEvidenceIndex([document()])
        self.as_of = date(2026, 11, 17)

    def test_returns_specific_passages_with_provenance(self):
        hits = self.index.search("resistance checks", as_of=self.as_of)
        self.assertEqual(hits[0].passage_id, "SYN-GUIDE#resistance-testing-01")
        self.assertEqual(hits[0].citation_id, hits[0].passage_id)
        self.assertEqual(hits[0].document_id, "SYN-GUIDE")
        self.assertEqual(hits[0].heading_path[-1], "Resistance Testing")
        self.assertEqual(hits[0].version, "test")

    def test_heading_words_count_toward_ranking(self):
        hits = self.index.search("viral load", as_of=self.as_of)
        self.assertEqual(hits[0].passage_id, "SYN-GUIDE#viral-load-monitoring-01")

    def test_one_document_can_return_several_passages(self):
        hits = self.index.search("months", as_of=self.as_of, limit=10)
        self.assertGreater(len({h.passage_id for h in hits}), 1)
        self.assertEqual({h.document_id for h in hits}, {"SYN-GUIDE"})

    def test_excerpt_is_the_full_passage(self):
        hit = self.index.search("viral load", as_of=self.as_of)[0]
        passage = {p.passage_id: p for p in self.index.passages["SYN-GUIDE"]}[hit.passage_id]
        self.assertEqual(hit.excerpt, passage.text)

    def test_judge_resolves_passage_citations(self):
        hits = tuple(self.index.search("viral load", as_of=self.as_of))
        cited = Claim("Synthetic beacons should be checked every three months.",
                      ("SYN-GUIDE#viral-load-monitoring-01",))
        self.assertEqual(judge_claim(cited, hits).status, JudgeStatus.REVIEW_REQUIRED)
        whole_doc = Claim(cited.text, ("SYN-GUIDE",))
        self.assertEqual(judge_claim(whole_doc, hits).status, JudgeStatus.ABSTAIN)

if __name__ == "__main__":
    unittest.main()
