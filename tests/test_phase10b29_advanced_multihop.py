"""Phase 10B.29 regression tests for implicit participial bridge detection & grounded two-hop chaining."""

from __future__ import annotations

import asyncio

from app.core.query_planner import LightweightQueryPlanner, extract_bridge_entity
from app.core.query_processor import SmartQueryProcessor
from app.core.search_engine import CandidateDocument, CompositeSearchEngine
from app.utils.safe_http import SafeHttpClient


def test_explicit_and_implicit_bridge_examples_and_single_hop_control() -> None:
    qp = SmartQueryProcessor()
    planner = LightweightQueryPlanner()

    # Example 1: implicit participial bridge
    p1 = planner.plan(qp.process("Which subsidiary of Alphabet operates the video platform launched in 2005?"))
    assert p1.is_multi_hop is True
    assert p1.reason == "bridge_hop"
    assert len(p1.subqueries) == 2
    assert p1.subqueries[0].reason == "bridge_inner_hop"
    assert "video platform launched in 2005" in p1.subqueries[0].query.lower()
    assert p1.subqueries[1].reason == "bridge_outer_hop"
    assert "alphabet" in p1.subqueries[1].query.lower()

    # Example 2: explicit relative bridge
    p2 = planner.plan(qp.process("Who founded the company that acquired Slack in 2021?"))
    assert p2.is_multi_hop is True
    assert p2.reason == "bridge_hop"
    assert "slack in 2021" in p2.subqueries[0].query.lower()

    # Example 3: explicit ownership bridge
    p3 = planner.plan(qp.process("What is the headquarters city of the company that owns Instagram?"))
    assert p3.is_multi_hop is True
    assert p3.reason == "bridge_hop"
    assert "instagram" in p3.subqueries[0].query.lower()

    # Example 4: ordinary single-hop control
    p4 = planner.plan(qp.process("What is the capital of France?"))
    assert p4.is_multi_hop is False
    assert p4.reason == "single_hop"


def test_extract_bridge_entity_never_invents_and_filters_query_terms() -> None:
    empty = extract_bridge_entity([], exclude_text="company that acquired Slack")
    assert empty is None

    # Only generic/excluded text -> returns None instead of fabricating an entity
    generic_only = [
        CandidateDocument(
            url="https://example.org/a",
            title="Overview of the Company",
            snippet="Generic overview about Slack acquisition news.",
        )
    ]
    assert extract_bridge_entity(generic_only, exclude_text="Who founded the company that acquired Slack") is None

    # Grounded intermediate entity in title + snippet -> extracted cleanly
    grounded = [
        CandidateDocument(
            url="https://en.wikipedia.org/wiki/YouTube",
            title="YouTube",
            snippet="YouTube is an online video sharing platform launched in 2005.",
        )
    ]
    assert extract_bridge_entity(
        grounded,
        exclude_text="Which subsidiary of Alphabet operates the video platform launched in 2005?",
    ) == "YouTube"


def test_grounded_two_hop_chaining_provenance_and_fallback() -> None:
    class _Primary:
        name = "primary"

        def __init__(self) -> None:
            self.queries: list[str] = []

        async def search(self, query: str, *, limit: int, account=None):
            self.queries.append(query)
            ql = query.lower()
            if "launched in 2005" in ql and "subsidiary" not in ql:
                return []  # Simulate empty primary on hop 1 -> triggers fallback!
            if "youtube" in ql:
                return [
                    CandidateDocument(
                        url="https://abc.xyz/subsidiaries",
                        title="Alphabet Subsidiaries - Google LLC",
                        snippet="Google LLC operates YouTube as a subsidiary of Alphabet.",
                        published_date="2026-01-15",
                    )
                ]
            return [
                CandidateDocument(
                    url=f"https://example.org/gen/{i}",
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
                    url="https://en.wikipedia.org/wiki/YouTube",
                    title="YouTube",
                    snippet="YouTube is a video platform launched in 2005.",
                    published_date="2025-10-01",
                )
            ]

    primary = _Primary()
    secondary = _Secondary()
    engine = CompositeSearchEngine(
        http_client=SafeHttpClient(resolve_dns=False),
        fallback_providers=[primary, secondary],
        min_candidates_before_stop=5,
        multihop_enabled=True,
    )
    pq = SmartQueryProcessor().process("Which subsidiary of Alphabet operates the video platform launched in 2005?")
    results = asyncio.run(engine.search(pq, limit=10))

    assert any("launched in 2005" in q.lower() for q in secondary.queries)
    assert any("youtube" in q.lower() for q in primary.queries)
    yt = [r for r in results if "YouTube" == r.title]
    google = [r for r in results if "Google LLC" in r.title]
    assert yt and yt[0].metadata.get("retrieval_step") == "subquery"
    assert google and google[0].metadata.get("retrieval_step") == "bridge_hop2"
    assert google[0].metadata.get("bridge_entity") == "YouTube"
    assert google[0].published_date == "2026-01-15"
    assert len({r.url for r in results}) == len(results)


def test_bridge_hop_handles_all_empty_without_inventing_entities() -> None:
    class _EmptyOnSub:
        name = "empty_sub"

        def __init__(self) -> None:
            self.queries: list[str] = []

        async def search(self, query: str, *, limit: int, account=None):
            self.queries.append(query)
            if "acquired" in query.lower() and "who founded" not in query.lower():
                return []
            return [
                CandidateDocument(
                    url=f"https://example.org/x/{i}",
                    title=f"Item {i}",
                    snippet="No intermediate entity here.",
                )
                for i in range(5)
            ]

    prov = _EmptyOnSub()
    engine = CompositeSearchEngine(
        http_client=SafeHttpClient(resolve_dns=False),
        fallback_providers=[prov],
        min_candidates_before_stop=5,
        multihop_enabled=True,
    )
    pq = SmartQueryProcessor().process("Who founded the company that acquired Slack in 2021?")
    results = asyncio.run(engine.search(pq, limit=10))
    assert results
    assert all(r.metadata.get("bridge_entity") is None for r in results)
