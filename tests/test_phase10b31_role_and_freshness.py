"""Phase 10B.31 regression tests for role-specific ranking & freshness calibration."""

from __future__ import annotations

from datetime import date

from app.core.query_processor import SmartQueryProcessor
from app.core.ranking_engine import BM25RankingEngine
from app.core.search_engine import CandidateDocument


def test_same_query_ranks_distinct_primary_source_first_for_each_of_six_roles() -> None:
    qp = SmartQueryProcessor()
    ranker = BM25RankingEngine(reference_date=date(2026, 12, 27))
    candidates = [
        CandidateDocument(
            url="https://docs.acme.com/security/isolation",
            title="Acme Security Isolation Advisory",
            snippet="CVE advisory, sandbox tenant isolation, vulnerability remediation, and compliance bulletin.",
        ),
        CandidateDocument(
            url="https://docs.acme.com/reference/runtime",
            title="Acme Runtime Architecture Specification",
            snippet="CPU, memory limits, p95 latency benchmark, timeout, and throughput documentation.",
        ),
        CandidateDocument(
            url="https://acme.com/pricing",
            title="Acme Pricing Plans and Billing",
            snippet="Monthly tier fee, usage cost, overage charge, and enterprise billing rate.",
        ),
        CandidateDocument(
            url="https://sec.gov/Archives/edgar/data/1/acme-10k.htm",
            title="Acme Corp Form 10-K Annual Filing",
            snippet="Audited annual report with revenue, earnings, margin guidance, and investor disclosure.",
        ),
        CandidateDocument(
            url="https://court.gov/opinions/acme-v-state",
            title="Acme v. State Court Opinion",
            snippet="Judicial holding, statute interpretation, precedent, and amendment jurisdiction.",
        ),
        CandidateDocument(
            url="https://acme.com/press/notice-2026",
            title="Acme Official Public Statement Notice",
            snippet="Official press statement, primary record date, and investigation transcript.",
        ),
    ]
    expected = {
        "security": "security/isolation",
        "engineering": "reference/runtime",
        "finance": "/pricing",
        "investor": "sec.gov",
        "legal": "court.gov",
        "journalist": "press/notice-2026",
    }
    for role, needle in expected.items():
        ranked = ranker.rank(qp.process("Acme platform", role=role), candidates)
        assert needle in ranked[0].url, f"role={role} got {ranked[0].url}"


def test_superseded_document_is_not_double_penalized_and_bad_dates_safe() -> None:
    qp = SmartQueryProcessor()
    ranker = BM25RankingEngine(reference_date=date(2026, 12, 27))

    # Superseded doc ranks cleanly below active replacement without stacked -0.14 + -0.05 penalty.
    c_sup = [
        CandidateDocument(
            url="https://www.rfc-editor.org/rfc/rfc7231.html",
            title="RFC 7231 - HTTP/1.1 Semantics",
            snippet="This document is obsoleted by RFC 9110. GET method semantics.",
            published_date="2014-06-01",
        ),
        CandidateDocument(
            url="https://www.rfc-editor.org/rfc/rfc9110.html",
            title="RFC 9110 - HTTP Semantics",
            snippet="RFC 9110 obsoletes RFC 7231. GET method semantics.",
            published_date="2022-06-01",
        ),
    ]
    ranked = ranker.rank(qp.process("HTTP semantics GET method"), c_sup)
    assert ranked[0].url.endswith("rfc9110.html")
    assert ranked[1].url.endswith("rfc7231.html")

    # Malformed or missing dates must never crash or fabricate dates.
    c_bad = [
        CandidateDocument(url="https://docs.python.org/3/a", title="Python Guide A", snippet="Official Python asyncio guide.", published_date="not-a-date"),
        CandidateDocument(url="https://docs.python.org/3/b", title="Python Guide B", snippet="Official Python asyncio guide.", published_date="2026-99-99"),
        CandidateDocument(url="https://docs.python.org/3/c", title="Python Guide C", snippet="Official Python asyncio guide.", published_date=None),
    ]
    ranked_bad = ranker.rank(qp.process("Python asyncio guide"), c_bad)
    assert len(ranked_bad) == 3
    assert all(r.date is None for r in ranked_bad)
    assert all(r.breakdown["freshness"] == 0.5 for r in ranked_bad)
