"""Phase 10B.30 regression tests for claim-to-source evidence accuracy & polarity detection."""

from __future__ import annotations

import pytest

from app.core.evidence_verifier import DefaultEvidenceVerifier, verify_claims_across_sources
from app.core.query_processor import SmartQueryProcessor
from app.core.ranking_engine import BM25RankingEngine
from app.core.search_engine import CandidateDocument
from app.core.source_comparator import ComparableSource


@pytest.mark.parametrize(
    ("content", "query"),
    [
        ("The free tier does not support custom domains or SSO.", "Does the free tier support custom domains?"),
        ("The free tier does not include custom domains.", "Does the free tier include custom domains?"),
        ("The starter plan does not charge overage fees.", "Does the starter plan charge overage fees?"),
    ],
)
def test_negated_non_legal_claims_flagged_as_contradictory_not_supported(content: str, query: str) -> None:
    ev = DefaultEvidenceVerifier()
    res = ev.verify(url="https://example.org/faq", content=content, query=query)
    assert res.status == "contradictory"
    assert "polarity_tension" in res.conflicts
    assert res.warnings


def test_ranker_rewards_concrete_financial_evidence_over_topical_mention() -> None:
    qp = SmartQueryProcessor()
    ranker = BM25RankingEngine()
    cands = [
        CandidateDocument(
            url="https://blog.example.com/acme-overview",
            title="Acme Corp Q4 2025 Revenue Outlook",
            snippet="Investors are watching Acme Corp Q4 2025 revenue closely this quarter as the market shifts.",
        ),
        CandidateDocument(
            url="https://ir.acme.com/earnings/q4-2025",
            title="Acme Corp Q4 2025 Earnings Release",
            snippet="Acme Corp reported Q4 2025 revenue of $482.5 million, up 14% year over year.",
        ),
    ]
    ranked = ranker.rank(qp.process("Acme Corp Q4 2025 revenue"), cands)
    assert "ir.acme.com" in ranked[0].url
    assert ranked[0].breakdown["quality"] > ranked[1].breakdown["quality"]


def test_multisource_excludes_copies_and_preserves_numeric_conflicts() -> None:
    # Copied/mirrored source must NEVER count as independent corroboration.
    rep_copy = verify_claims_across_sources(
        claim="Acme Corp Q4 2025 revenue was $482.5 million",
        sources=[
            ComparableSource(
                url="https://ir.acme.com/q4",
                title="Q4",
                text="Acme Corp Q4 2025 revenue was $482.5 million.",
                date="2026-01-20",
            ),
            ComparableSource(
                url="https://repost.example.net/q4",
                title="Q4",
                text="Acme Corp Q4 2025 revenue was $482.5 million.",
                date="2026-01-21",
            ),
        ],
    )
    assert rep_copy.independent_clusters == 1
    assert rep_copy.supporting_clusters == 1
    assert rep_copy.corroborated is False

    # Conflicting numeric values across independent sources must be preserved as contradictory.
    rep_conflict = verify_claims_across_sources(
        claim="Basic plan monthly fee",
        sources=[
            ComparableSource(
                url="https://vendor.example.com/pricing",
                title="Pricing",
                text="The basic plan monthly fee is $19 per month.",
                date="2026-02-01",
            ),
            ComparableSource(
                url="https://review.example.org/pricing",
                title="Review",
                text="The basic plan monthly fee is $29 per month.",
                date="2026-02-02",
            ),
        ],
    )
    assert rep_conflict.status == "contradictory"
    assert any("19" in c and "29" in c for c in rep_conflict.conflicts)
