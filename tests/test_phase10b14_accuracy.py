"""Phase 10B.14 regression tests: multi-hop interleaving, bidirectional role diversity,
freshness date-role precision, root-versioned docs, docs-vs-blog, and CTA/FAQ boilerplate."""

from __future__ import annotations

import asyncio
from datetime import date

from app.core.content_extractor import StructuredContentExtractor
from app.core.freshness_checker import DefaultFreshnessChecker
from app.core.query_planner import LightweightQueryPlanner
from app.core.query_processor import SmartQueryProcessor
from app.core.ranking_engine import BM25RankingEngine
from app.core.search_engine import (
    CandidateDocument,
    CompositeSearchEngine,
    _lacks_role_diversity,
)
from app.core.webpage_fetcher import FetchedPage
from app.utils.safe_http import SafeHttpClient


class _FakeProvider:
    name = "fake_primary"

    def __init__(self, primary_results: list[CandidateDocument], subquery_results: dict[str, list[CandidateDocument]] | None = None) -> None:
        self.primary_results = primary_results
        self.subquery_results = subquery_results or {}
        self.queries: list[str] = []

    async def search(self, query: str, *, limit: int, account=None) -> list[CandidateDocument]:
        self.queries.append(query)
        if len(self.queries) > 1:
            for key, items in self.subquery_results.items():
                if key.lower() in query.lower():
                    return list(items[:limit])
        return list(self.primary_results[:limit])


def test_multihop_shared_predicate_and_interleaving_prevents_tail_truncation() -> None:
    """Multi-hop subquery keeps shared predicate and interleaved recoveries survive cap=20."""
    qp = SmartQueryProcessor()
    processed = qp.process("What river flows past Harvard University and Boston College?")
    plan = LightweightQueryPlanner(max_subqueries=2).plan(processed)
    assert plan.is_multi_hop
    assert len(plan.subqueries) == 2
    assert any("boston college" in sq.query.lower() and "river" in sq.query.lower() for sq in plan.subqueries)

    # Full 20 primary candidates that mention only Harvard (missing Boston College).
    primary = [
        CandidateDocument(
            url=f"https://example-{i}.org/harvard-{i}",
            title=f"Harvard University River Guide {i}",
            snippet="The river flows past Harvard University campus.",
            origin="fake_primary",
        )
        for i in range(20)
    ]
    sub_recovery = [
        CandidateDocument(
            url="https://official-geo.org/boston-college-charles",
            title="Boston College Charles River Basin",
            snippet="The Charles River flows past both Boston College and Harvard University.",
            origin="fake_primary",
        )
    ]
    provider = _FakeProvider(primary, {"boston college": sub_recovery})
    engine = CompositeSearchEngine(SafeHttpClient(), fallback_providers=[provider], max_candidates=20)
    results = asyncio.run(engine.search(processed, limit=20))
    urls = [c.url for c in results]
    assert "https://official-geo.org/boston-college-charles" in urls
    assert len(provider.queries) == 2
    assert provider.queries[0] == processed.normalized_query


def test_bidirectional_role_diversity_security_and_sales() -> None:
    """Security rejects limits-only as sufficient; sales triggers when docs-only dominates."""
    qp = SmartQueryProcessor()

    pricing_pool = [
        CandidateDocument(url="https://vendor.example/pricing", title="Vendor Pricing", snippet="Monthly plans and cost."),
        CandidateDocument(url="https://vendor.example/billing", title="Billing FAQ", snippet="Usage billing rates."),
        CandidateDocument(url="https://vendor.example/limits", title="Runtime Limits", snippet="CPU and memory limits."),
    ]
    sec_q = qp.process("Vendor platform", role="security")
    assert _lacks_role_diversity(pricing_pool, sec_q) is True

    eng_q = qp.process("Vendor platform", role="engineering")
    assert _lacks_role_diversity(pricing_pool, eng_q) is False

    docs_only_pool = [
        CandidateDocument(url="https://vendor.example/docs/runtime", title="Runtime Guide", snippet="Technical overview."),
        CandidateDocument(url="https://vendor.example/reference/api", title="API Reference", snippet="Endpoints."),
        CandidateDocument(url="https://vendor.example/security/isolation", title="Isolation Model", snippet="Sandbox."),
    ]
    sales_q = qp.process("Vendor platform", role="sales")
    assert _lacks_role_diversity(docs_only_pool, sales_q) is True


def test_freshness_distinguishes_release_and_archived_dates() -> None:
    """Active release date wins over archive date; historical query preserves archive date."""
    checker = DefaultFreshnessChecker()
    ref = date(2026, 12, 27)

    live_res = checker.assess(
        "Release date: 2026-05-10. Archived on 2024-01-02 snapshot copy.",
        reference_date=ref,
    )
    assert live_res.effective_date == "2026-05-10"
    assert "release_date" in live_res.labeled_dates
    assert "archived_date" in live_res.labeled_dates

    archive_only_live = checker.assess("Archived on 2022-03-15.", reference_date=ref, is_historical=False)
    assert archive_only_live.effective_date is None

    archive_only_hist = checker.assess("Archived on 2022-03-15.", reference_date=ref, is_historical=True)
    assert archive_only_hist.effective_date == "2022-03-15"


def test_root_versioned_docs_and_docs_over_blog_same_host() -> None:
    """Root-versioned doc URLs (docs.python.org/3.12 vs /3.9) and /docs/ vs /blog/ rank cleanly."""
    qp = SmartQueryProcessor()
    ranker = BM25RankingEngine(reference_date=date(2026, 12, 27))

    py_q = qp.process("python asyncio documentation")
    py_cands = [
        CandidateDocument(
            url="https://docs.python.org/3.9/library/asyncio.html",
            title="asyncio — Asynchronous I/O",
            snippet="Python asyncio documentation for tasks and event loops.",
        ),
        CandidateDocument(
            url="https://docs.python.org/3.12/library/asyncio.html",
            title="asyncio — Asynchronous I/O",
            snippet="Python asyncio documentation for tasks and event loops.",
        ),
    ]
    py_ranked = ranker.rank(py_q, py_cands, limit=2)
    assert py_ranked[0].url == "https://docs.python.org/3.12/library/asyncio.html"

    # Explicit older version request still honors 3.9.
    py_old_q = qp.process("python 3.9 asyncio documentation")
    py_old_ranked = ranker.rank(py_old_q, py_cands, limit=2)
    assert py_old_ranked[0].url == "https://docs.python.org/3.9/library/asyncio.html"

    # Engineering role prefers /run/docs/ over /blog/ on the same official host.
    cloud_q = qp.process("cloud run concurrency limits", role="engineering")
    cloud_cands = [
        CandidateDocument(
            url="https://cloud.google.com/blog/products/containers/cloud-run-concurrency-limits",
            title="Cloud Run Concurrency Limits",
            snippet="Overview of concurrency limits and scaling on Cloud Run.",
        ),
        CandidateDocument(
            url="https://cloud.google.com/run/docs/about-concurrency",
            title="Cloud Run Concurrency Limits",
            snippet="Official documentation of concurrency limits and scaling on Cloud Run.",
        ),
    ]
    cloud_ranked = ranker.rank(cloud_q, cloud_cands, limit=2)
    assert cloud_ranked[0].url == "https://cloud.google.com/run/docs/about-concurrency"


def test_cta_faq_and_written_by_boilerplate_demoted_in_compact_outline() -> None:
    """CTA/FAQ/author headings are suppressed unless queried, keeping exact evidence slices first."""
    html = """
    <html><body>
      <h2>Written by Jane Doe</h2>
      <p>Staff writer covering cloud platforms and pricing limits.</p>
      <h2>Ready to get started</h2>
      <p>Book a demo or contact sales to discuss enterprise plans and limits.</p>
      <h2>FAQ</h2>
      <p>Frequently asked questions about our newsletter and demos.</p>
      <h2>Concurrency Specification</h2>
      <p>Each container instance supports up to 80 concurrent requests by default (maximum 1,000).</p>
    </body></html>
    """
    page = FetchedPage(
        url="https://example.org/docs/limits",
        final_url="https://example.org/docs/limits",
        status_code=200,
        content_type="text/html; charset=utf-8",
        body=html.encode("utf-8"),
    )
    ext = StructuredContentExtractor()
    slices, _, _ = ext.extract_all(page)
    outline = ext.rank_slices(slices, "maximum concurrent requests limit", compact=True)
    titles = [s.title for s in outline]
    assert titles[0] == "Concurrency Specification"
    assert not any(t in {"Written by Jane Doe", "Ready to get started", "FAQ"} for t in titles)
