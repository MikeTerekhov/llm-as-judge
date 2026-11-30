"""Research-only, deterministic assessment pipeline with evidence-grounding gates.

No regimen recommendations or clinical safety determinations are produced.
"""
from dataclasses import dataclass
from datetime import date
from enum import Enum
from typing import Protocol

from .models import ClinicalCase
from .validation import review_case
from .evidence_engine import EvidenceHit, LocalEvidenceIndex


class AssessmentStatus(str, Enum):
    ABSTAIN = "abstain"
    EVIDENCE_REVIEW = "evidence_review"


@dataclass(frozen=True)
class Claim:
    text: str
    evidence_ids: tuple[str, ...]


@dataclass(frozen=True)
class Assessment:
    case_id: str
    status: AssessmentStatus
    claims: tuple[Claim, ...]
    evidence: tuple[EvidenceHit, ...]
    warnings: tuple[str, ...]
    disclaimer: str = "Synthetic research only. Not validated for diagnosis, prescribing, or clinical care."
    queries: tuple[str, ...] = ()


class ClaimGenerator(Protocol):
    def generate(self, case: ClinicalCase, evidence: tuple[EvidenceHit, ...]) -> tuple[Claim, ...]:
        """Untrusted model output; must pass citation and scope validation."""
        ...


class NoClaimsGenerator:
    def generate(self, case: ClinicalCase, evidence: tuple[EvidenceHit, ...]) -> tuple[Claim, ...]:
        return ()


def validate_claims(claims: tuple[Claim, ...], evidence: tuple[EvidenceHit, ...]) -> tuple[str, ...]:
    """Validate provenance references, not medical correctness or entailment."""
    known = {hit.citation_id for hit in evidence}
    errors = []
    for i, claim in enumerate(claims):
        if not claim.text.strip():
            errors.append(f"Claim {i} is blank.")
        if not claim.evidence_ids or any(ref not in known for ref in claim.evidence_ids):
            errors.append(f"Claim {i} has missing or unknown citations.")
    return tuple(errors)


class AssessmentPipeline:
    def __init__(self, index: LocalEvidenceIndex, generator: ClaimGenerator | None = None):
        self.index = index
        self.generator = generator or NoClaimsGenerator()

    def assess(self, case: ClinicalCase, query: str | None = None, *,
               as_of: date | None = None) -> Assessment:
        """Retrieve evidence for the case and screen any generated claims.

        Without `query`, one search per topic is built from the case's fields
        (`query_builder.build_queries`). A `query` string runs that single search instead.
        """
        from .query_builder import build_queries, retrieve_for_case

        review = review_case(case)
        if not review.ready_for_evidence_review:
            return Assessment(case.case_id, AssessmentStatus.ABSTAIN, (), (), review.warnings)
        if query is None:
            topics = build_queries(case)
            queries = tuple(f"{t.topic}: {t.query}" for t in topics)
            evidence = retrieve_for_case(self.index, topics, as_of=as_of)
        else:
            queries = (query,)
            evidence = tuple(self.index.search(query, as_of=as_of))

        def result(status, claims, hits, warnings):
            return Assessment(case.case_id, status, claims, hits, warnings, queries=queries)

        if not evidence:
            return result(AssessmentStatus.ABSTAIN, (), (),
                          ("No matching current evidence; abstain from assessment.",))
        # The generator is optional and untrusted. No automated clinical endorsement.
        try:
            claims = tuple(self.generator.generate(case, evidence))
            errors = validate_claims(claims, evidence)
        except Exception:
            return result(AssessmentStatus.ABSTAIN, (), evidence,
                          ("Claim generation failed; abstain.",))
        if errors or not claims:
            return result(AssessmentStatus.ABSTAIN, (), evidence,
                          errors or ("No substantiated claims supplied; abstain.",))
        # Citation existence is not clinical correctness: this status only queues review.
        return result(AssessmentStatus.EVIDENCE_REVIEW, claims, evidence,
                      ("Citations verified by identifier only; clinician must verify claims against sources.",))
