"""Keep the evidence-review prototype's fictional fixtures internally consistent.

The page computes each statement's status from these fields with the same rules as
the pipeline: a quote missing from its passage blocks; any failed check flags;
nothing is approved automatically.
"""
import json
import re
import unittest
from pathlib import Path

FIXTURES = Path(__file__).resolve().parents[1] / "frontend/app/review/review-fixtures.json"

def status(claim, passages):
    passage = passages.get(claim["citation"])
    if passage is None or claim["quote"] not in passage["text"]:
        return "blocked"
    if (claim["lexical"] != "review_required" or claim["nli"]["verdict"] != "supported"
            or claim["conditional"]):
        return "flagged"
    return "review"

class ReviewPrototypeTests(unittest.TestCase):
    def setUp(self):
        self.data = json.loads(FIXTURES.read_text(encoding="utf-8"))
        self.passages = {p["passage_id"]: p for p in self.data["passages"]}

    def test_passage_ids_match_the_splitter_format(self):
        self.assertEqual(len(self.passages), len(self.data["passages"]))
        for passage_id, passage in self.passages.items():
            self.assertRegex(passage_id, r"^[A-Z0-9-]+#[a-z0-9-]+-\d{2}$")
            self.assertTrue(passage_id.startswith(passage["document_id"] + "#"))
            self.assertRegex(passage["sha256_digest"], r"^[0-9a-f]{64}$")

    def test_statuses_follow_the_pipeline_rules(self):
        seen = set()
        for case in self.data["cases"]:
            for claim in case["claims"]:
                self.assertEqual(status(claim, self.passages), claim["expected_status"], claim["text"])
                seen.add(claim["expected_status"])
        self.assertEqual(seen, {"review", "flagged", "blocked"})  # every state is shown

    def test_citations_and_conflicts_point_at_retrieved_text(self):
        for case in self.data["cases"]:
            retrieved = set(case["retrieved"])
            self.assertTrue(retrieved <= set(self.passages))
            for claim in case["claims"]:
                self.assertIn(claim["citation"], retrieved)
                conflict = claim["nli"].get("conflict")
                if conflict:
                    self.assertEqual(claim["nli"]["verdict"], "contradicted")
                    self.assertIn(conflict, self.passages[claim["citation"]]["text"])

    def test_clearly_fictional(self):
        self.assertIn("Fictional", self.data["notice"])
        for passage in self.data["passages"]:
            self.assertIn("interface test", passage["title"])
        for case in self.data["cases"]:
            self.assertTrue(case["case_id"].startswith("SYN-"))
        text = json.dumps(self.data).lower()
        self.assertIsNone(re.search(r"\bpatient\b", text))

if __name__ == "__main__":
    unittest.main()
