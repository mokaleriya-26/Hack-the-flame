"""Phase 12 — Blocker 2 claim-to-source evidence verification regression tests."""

from __future__ import annotations

from app.core.evidence_verifier import (
    DefaultEvidenceVerifier,
    verify_claims_across_sources,
)
from app.core.source_comparator import ComparableSource


def test_1_exact_claim_supported_by_exact_sentence() -> None:
    ver = DefaultEvidenceVerifier()
    text = (
        "Overview of regional transit operations. "
        "Webhook delivery logs are retained for 14 days in encrypted storage."
    )
    res = ver.verify("https://docs.example.org/webhooks", text, "Webhook delivery logs are retained for 14 days")
    assert res.status == "supported"
    assert res.supporting_quotes and "14 days" in res.supporting_quotes[0]
    assert res.records[0].source_url == "https://docs.example.org/webhooks"
    assert res.records[0].quote in text


def test_2_incorrect_numerical_claim_rejected() -> None:
    ver = DefaultEvidenceVerifier()
    text = "Webhook delivery logs are retained for 14 days in encrypted storage."
    res = ver.verify("https://docs.example.org/webhooks", text, "Webhook delivery logs are retained for 30 days")
    assert res.status == "contradictory"
    assert any("value_mismatch" in c for c in res.conflicts)


def test_3_up_to_percentage_vs_exact_percentage_qualified() -> None:
    ver = DefaultEvidenceVerifier()
    text = "Enterprise compression reduces payload size by up to 40% depending on document structure."
    res = ver.verify("https://docs.example.org/perf", text, "Enterprise compression reduces payload size by 40%")
    assert res.status != "supported"
    assert res.status == "related_only"
    assert any("up to" in w.detail.lower() for w in res.warnings)


def test_4_linked_unopened_study_rejected_as_missing_evidence() -> None:
    ver = DefaultEvidenceVerifier()
    text = "See the linked study at https://external.example.org/paper.pdf for battery degradation findings."
    res = ver.verify("https://blog.example.org/summary", text, "Battery degradation study findings")
    assert res.status == "missing_evidence"
    assert res.supporting_quotes == []


def test_5_contradictory_sources_detected() -> None:
    sources = [
        ComparableSource(
            url="https://docs.example.org/v1",
            title="API Limits",
            text="Standard tier allows 100 req/s per workspace.",
            date="2026-01-10",
            trust=0.85,
        ),
        ComparableSource(
            url="https://status.vendor.io/limits",
            title="Workspace Throughput",
            text="Standard tier allows 500 req/s per workspace.",
            date="2026-05-01",
            trust=0.80,
        ),
    ]
    report = verify_claims_across_sources("Standard tier allows 100 req/s per workspace", sources)
    assert report.status == "contradictory"
    assert report.corroborated is False
    assert report.conflicts


def test_6_partially_supported_and_wrong_plan_number_binding() -> None:
    ver = DefaultEvidenceVerifier()
    # Partial: vague overlap without the claimed percentage/unit
    partial_text = "Enterprise compression improves storage efficiency for large archives."
    r_partial = ver.verify("https://docs.example.org/storage", partial_text, "Enterprise compression saves 40% storage")
    assert r_partial.status == "related_only"

    # Plan/entity number mismatch: $25 belongs to Plan Basic, while Plan Pro costs $79
    plan_text = "Plan Basic costs $25 per month. Plan Pro costs $79 per month."
    r_plan = ver.verify("https://vendor.example.org/pricing", plan_text, "Plan Pro costs $25 per month")
    assert r_plan.status == "contradictory"
    assert any("mismatch" in c for c in r_plan.conflicts)


def test_7_multiple_claims_with_different_evidence() -> None:
    ver = DefaultEvidenceVerifier()
    doc = (
        "The standard API timeout is 15 seconds for synchronous calls. "
        "Maximum upload payload size is 16 MB per request."
    )
    r1 = ver.verify("https://api.example.org/spec", doc, "Standard API timeout is 15 seconds")
    r2 = ver.verify("https://api.example.org/spec", doc, "Maximum upload payload size is 16 MB")
    assert r1.status == "supported" and "15 seconds" in r1.supporting_quotes[0]
    assert r2.status == "supported" and "16 MB" in r2.supporting_quotes[0]


def test_8_evidence_combined_from_two_separate_sources() -> None:
    sources = [
        ComparableSource(
            url="https://official-alpha.org/history",
            title="Alpha Tower",
            text="Alpha Tower was designed by Elena Vance in 1920.",
            trust=0.85,
        ),
        ComparableSource(
            url="https://museum-beta.edu/bio",
            title="Elena Vance Biography",
            text="Elena Vance was born in Lyon in 1888.",
            trust=0.85,
        ),
    ]
    report = verify_claims_across_sources(
        "Alpha Tower was designed by Elena Vance who was born in Lyon in 1888",
        sources,
    )
    assert report.status == "supported"
    assert report.independent_clusters == 2
    assert len([r for r in report.records if r.quote]) == 2


def test_9_misleading_keyword_stuffed_page_rejected() -> None:
    ver = DefaultEvidenceVerifier()
    stuffed = "backup retention policy backup retention policy backup retention policy backup retention policy."
    res = ver.verify("https://seo.example.com/spam", stuffed, "Backup retention policy is 90 days")
    assert res.status == "missing_evidence"
    assert res.supporting_quotes == []


def test_10_unsupported_claim_dropped() -> None:
    ver = DefaultEvidenceVerifier()
    text = "The facility operates Monday through Friday from 08:00 to 17:00."
    res = ver.verify("https://office.example.org/hours", text, "The facility charges a $50 parking fee")
    assert res.status == "missing_evidence"
    assert res.supporting_quotes == []
