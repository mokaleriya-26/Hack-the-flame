"""Phase 10B.18 regression tests: edition-year tie-breaking, English locale preference,
and embedded-userinfo URL trust demotion."""

from __future__ import annotations

from datetime import date

from app.core.query_processor import SmartQueryProcessor
from app.core.ranking_engine import BM25RankingEngine
from app.core.search_engine import CandidateDocument
from app.core.trust_scorer import analyze_source_authenticity


def test_recency_query_prefers_newest_edition_year_in_url_and_title() -> None:
    """When query asks for newest/latest without pinning a year, 2026 beats tied 2025 and 2023."""
    qp = SmartQueryProcessor()
    ranker = BM25RankingEngine(reference_date=date(2026, 12, 27))

    q = qp.process("ACL anthology newest main conference proceedings")
    cands = [
        CandidateDocument(
            url="https://aclanthology.org/2023.acl-long.report.pdf",
            title="ACL 2023 Long Papers Report",
            snippet="ACL anthology main conference proceedings 2023.",
        ),
        CandidateDocument(
            url="https://aclanthology.org/events/acl-2025/",
            title="ACL 2025 Main Conference",
            snippet="ACL anthology main conference proceedings 2025.",
        ),
        CandidateDocument(
            url="https://aclanthology.org/events/acl-2026/",
            title="ACL 2026 Main Conference",
            snippet="ACL anthology main conference proceedings 2026.",
        ),
    ]
    ranked = ranker.rank(q, cands, limit=3)
    assert ranked[0].url == "https://aclanthology.org/events/acl-2026/"
    assert ranked[1].url == "https://aclanthology.org/events/acl-2025/"
    assert ranked[2].url == "https://aclanthology.org/2023.acl-long.report.pdf"

    # Explicit historical year request still honors 2023.
    q_hist = qp.process("ACL anthology 2023 main conference proceedings")
    ranked_hist = ranker.rank(q_hist, cands, limit=3)
    assert ranked_hist[0].url == "https://aclanthology.org/2023.acl-long.report.pdf"


def test_english_query_prefers_unprefixed_doc_over_localized_path_same_host() -> None:
    """English/ASCII queries prefer unprefixed docs.python.org/3.12 over /uk/3.12 on same host."""
    qp = SmartQueryProcessor()
    ranker = BM25RankingEngine(reference_date=date(2026, 12, 27))

    q = qp.process("Python asyncio documentation")
    cands = [
        CandidateDocument(
            url="https://docs.python.org/uk/3.12/library/asyncio.html",
            title="asyncio — Asynchronous I/O — Python 3.12",
            snippet="Python asyncio documentation for tasks and event loops.",
        ),
        CandidateDocument(
            url="https://docs.python.org/3.12/library/asyncio.html",
            title="asyncio — Asynchronous I/O — Python 3.12",
            snippet="Python asyncio documentation for tasks and event loops.",
        ),
        CandidateDocument(
            url="https://docs.python.org/3.9/library/asyncio.html",
            title="asyncio — Asynchronous I/O — Python 3.9",
            snippet="Python asyncio documentation for tasks and event loops.",
        ),
    ]
    ranked = ranker.rank(q, cands, limit=3)
    assert ranked[0].url == "https://docs.python.org/3.12/library/asyncio.html"
    assert ranked[0].score - ranked[1].score >= 0.05


def test_embedded_userinfo_url_flagged_suspicious_and_demoted() -> None:
    """URLs carrying embedded `user@host` credentials are marked low_value/suspicious and demoted."""
    auth = analyze_source_authenticity(
        "https://amir-raza@medium.com/google-developer-experts/cloud-run-guide",
        title="Cloud Run Guide",
    )
    assert auth.kind == "low_value"
    assert auth.is_suspicious is True
    assert auth.trust_delta <= -0.20

    qp = SmartQueryProcessor()
    ranker = BM25RankingEngine(reference_date=date(2026, 12, 27))
    q = qp.process("Cloud Run concurrency limits", role="engineering")
    cands = [
        CandidateDocument(
            url="https://amir-raza@medium.com/google-developer-experts/cloud-run-concurrency-limits",
            title="Cloud Run Concurrency Limits",
            snippet="Cloud Run concurrency limits and scaling guide.",
        ),
        CandidateDocument(
            url="https://cloud.google.com/run/docs/about-concurrency",
            title="About concurrency | Cloud Run Documentation",
            snippet="Cloud Run concurrency limits and scaling documentation.",
        ),
    ]
    ranked = ranker.rank(q, cands, limit=2)
    assert ranked[0].url == "https://cloud.google.com/run/docs/about-concurrency"
    assert ranked[1].trust < 0.45
