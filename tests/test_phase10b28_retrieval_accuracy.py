"""Phase 10B.28 regression tests for bridge multi-hop, role diversity, and freshness ranking."""

from __future__ import annotations

import asyncio
from datetime import date

from app.core.query_planner import LightweightQueryPlanner
from app.core.query_processor import SmartQueryProcessor
from app.core.ranking_engine import BM25RankingEngine
from app.core.search_engine import (
    CandidateDocument,
    CompositeSearchEngine,
    _lacks_role_diversity,
)
from app.utils.safe_http import SafeHttpClient


def test_bridge_multihop_detection_and_single_hop_guard() -> None:
    qp = SmartQueryProcessor()
    planner = LightweightQueryPlanner()

    p1 = planner.plan(qp.process("Who founded the company that acquired Slack in 2021?"))
    assert p1.is_multi_hop is True
    assert p1.reason == "bridge_hop"
    assert len(p1.subqueries) == 2
    assert "slack" in p1.subqueries[0].query.lower()
    assert "founded" in p1.subqueries[1].query.lower()

    # Ordinary single-hop queries must stay single-hop.
    for simple in (
        "What is the capital of France?",
        "Python asyncio documentation",
        "Apple FY2023 Form 10-K revenue",
    ):
        plan = planner.plan(qp.process(simple))
        assert plan.is_multi_hop is False, f"Unexpected multi-hop for: {simple}"


def test_multihop_subquery_falls_back_to_secondary_provider() -> None:
    class _Primary:
        name = "primary"

        async def search(self, query: str, *, limit: int, account=None):
            if "slack" in query.lower() and "who founded" not in query.lower():
                return []  # Simulate empty subquery response from primary provider
            return [
                CandidateDocument(
                    url=f"https://example.org/p/{i}",
                    title=f"Generic {i}",
                    snippet="Unrelated overview text.",
                )
                for i in range(5)
            ]

    class _Secondary:
        name = "secondary"

        def __init__(self) -> None:
            self.queries: list[str] = []

        async def search(self, query: str, *, limit: int, account=None):
            self.queries.append(query)
            return [
                CandidateDocument(
                    url="https://en.wikipedia.org/wiki/Salesforce",
                    title="Salesforce acquired Slack in 2021",
                    snippet="Salesforce completed the acquisition of Slack in 2021. Marc Benioff founded Salesforce.",
                )
            ]

    secondary = _Secondary()
    engine = CompositeSearchEngine(
        http_client=SafeHttpClient(resolve_dns=False),
        fallback_providers=[_Primary(), secondary],
        min_candidates_before_stop=5,
        multihop_enabled=True,
    )
    pq = SmartQueryProcessor().process("Who founded the company that acquired Slack in 2021?")
    results = asyncio.run(engine.search(pq, limit=10))
    assert secondary.queries, "Expected secondary provider fallback for empty subquery"
    assert any("Salesforce" in r.title for r in results)


def test_lacks_role_diversity_covers_all_roles_without_false_positive() -> None:
    qp = SmartQueryProcessor()
    generic_blogs = [
        CandidateDocument(
            url=f"https://techblog.example/post-{i}",
            title=f"Overview of Product {i}",
            snippet="Marketing overview and feature tour.",
        )
        for i in range(5)
    ]
    for role in ("legal", "journalist", "investor", "security", "engineering", "finance"):
        pq = qp.process("Acme product overview", role=role)
        assert _lacks_role_diversity(generic_blogs, pq) is True

    # When results already match role-expanded terms, diversity check must stay False.
    security_docs = [
        CandidateDocument(
            url="https://docs.acme.com/security/isolation",
            title="Acme Security Isolation Guide",
            snippet="Tenant sandbox isolation and vulnerability advisory details.",
        ),
        CandidateDocument(
            url="https://acme.com/overview",
            title="Acme Overview",
            snippet="General product overview.",
        ),
    ]
    pq_sec = qp.process("Acme product overview", role="security")
    assert _lacks_role_diversity(security_docs, pq_sec) is False


def test_ranker_prefers_newer_authoritative_source_and_preserves_historical_queries() -> None:
    qp = SmartQueryProcessor()
    ranker = BM25RankingEngine(reference_date=date(2026, 12, 27))

    cands = [
        CandidateDocument(
            url="https://docs.python.org/3/library/asyncio-old.html",
            title="Python Asyncio Policy Guide",
            snippet="Python asyncio policy guide for production services.",
            published_date="2020-02-01",
        ),
        CandidateDocument(
            url="https://docs.python.org/3/library/asyncio-new.html",
            title="Python Asyncio Policy Guide",
            snippet="Python asyncio policy guide for production services.",
            published_date="2026-11-01",
        ),
    ]
    ranked = ranker.rank(qp.process("Python asyncio policy guide"), cands)
    assert ranked[0].url.endswith("asyncio-new.html")
    assert ranked[0].score - ranked[1].score >= 0.10

    # A newer suspicious/low-trust page must NOT automatically beat an older authoritative doc.
    mixed = [
        CandidateDocument(
            url="https://docs.python.org/3/library/asyncio.html",
            title="Python Asyncio Guide",
            snippet="Official Python asyncio documentation.",
            published_date="2022-01-01",
        ),
        CandidateDocument(
            url="https://bit.ly/fake-asyncio-2026",
            title="Python Asyncio Guide",
            snippet="Official Python asyncio documentation.",
            published_date="2026-12-01",
        ),
    ]
    ranked_mixed = ranker.rank(qp.process("Python asyncio guide"), mixed)
    assert "docs.python.org" in ranked_mixed[0].url
