"""Phase 10B.19 focused regression tests for multi-hop comparison planning & superseded-doc ranking."""

from __future__ import annotations

from app.core.query_planner import LightweightQueryPlanner
from app.core.query_processor import SmartQueryProcessor
from app.core.ranking_engine import BM25RankingEngine
from app.core.search_engine import CandidateDocument


def test_comparison_planner_does_not_leak_version_numbers_or_drop_acronyms() -> None:
    qp = SmartQueryProcessor()
    planner = LightweightQueryPlanner()

    p_py = planner.plan(qp.process("Compare Python 3.11 and Python 3.12 asyncio performance"))
    assert p_py.is_multi_hop is True
    assert len(p_py.subqueries) == 2
    assert "3.11" in p_py.subqueries[0].query
    assert "3.12" not in p_py.subqueries[0].query
    assert "asyncio performance" in p_py.subqueries[0].query.lower()
    assert "3.12" in p_py.subqueries[1].query

    p_ssl = planner.plan(qp.process("Compare OpenSSL 1.1.1 and OpenSSL 3.0.12 TLS performance"))
    assert p_ssl.is_multi_hop is True
    assert "1.1.1" in p_ssl.subqueries[0].query
    assert "3.0.12" not in p_ssl.subqueries[0].query
    assert "tls performance" in p_ssl.subqueries[0].query.lower()

    p_react = planner.plan(qp.process("Compare React 18.2 and React 19.0 concurrent rendering"))
    assert p_react.is_multi_hop is True
    assert "18.2" in p_react.subqueries[0].query
    assert "19.0" not in p_react.subqueries[0].query
    assert "concurrent rendering" in p_react.subqueries[0].query.lower()


def test_ranker_prefers_active_rfc_over_explicitly_obsoleted_rfc() -> None:
    qp = SmartQueryProcessor()
    ranker = BM25RankingEngine()
    cands = [
        CandidateDocument(
            url="https://www.rfc-editor.org/rfc/rfc7231.html",
            title="RFC 7231 - HTTP/1.1 Semantics and Content",
            snippet="This document is obsoleted by RFC 9110. Section 4.3.1 GET method semantics.",
        ),
        CandidateDocument(
            url="https://www.rfc-editor.org/rfc/rfc9110.html",
            title="RFC 9110 - HTTP Semantics",
            snippet="RFC 9110 obsoletes RFC 7231. Section 9.3.1 GET method semantics.",
        ),
    ]

    unpinned = ranker.rank(qp.process("HTTP semantics GET method RFC", role="engineering"), cands)
    assert unpinned[0].url.endswith("rfc9110.html")
    assert unpinned[0].score > unpinned[1].score

    # Explicit pinned historical RFC query must still return RFC 7231 first.
    pinned = ranker.rank(qp.process("RFC 7231 HTTP semantics GET method", role="engineering"), cands)
    assert pinned[0].url.endswith("rfc7231.html")


def test_ranker_preserves_exact_historical_year_and_primary_legal_sec_sources() -> None:
    qp = SmartQueryProcessor()
    ranker = BM25RankingEngine()

    wc = ranker.rank(
        qp.process("1998 FIFA World Cup final winner France"),
        [
            CandidateDocument(
                url="https://en.wikipedia.org/wiki/2022_FIFA_World_Cup",
                title="2022 FIFA World Cup",
                snippet="Argentina won 2022. Previous winners include France in 1998.",
            ),
            CandidateDocument(
                url="https://en.wikipedia.org/wiki/1998_FIFA_World_Cup_final",
                title="1998 FIFA World Cup final",
                snippet="The 1998 FIFA World Cup final was won by France over Brazil.",
            ),
        ],
    )
    assert "1998_FIFA_World_Cup_final" in wc[0].url

    census = ranker.rank(
        qp.process("2010 US Census population Texas"),
        [
            CandidateDocument(
                url="https://data.census.gov/2020/texas",
                title="2020 Census Texas Population",
                snippet="Texas population in 2020 was 29,145,505, up from 25,145,561 in 2010.",
            ),
            CandidateDocument(
                url="https://data.census.gov/2010/texas",
                title="2010 Census Texas Population",
                snippet="Texas population in the 2010 US Census was 25,145,561.",
            ),
        ],
    )
    assert "/2010/" in census[0].url

    sec = ranker.rank(
        qp.process("Apple 2023 Form 10-K total net sales consolidated statements", role="finance"),
        [
            CandidateDocument(
                url="https://www.sec.gov/Archives/edgar/data/320193/000032019323000106/aapl-20230930.htm",
                title="Apple Inc. Form 10-K FY2023",
                snippet="Consolidated Statements of Operations. Total net sales $383,285 million.",
            ),
            CandidateDocument(
                url="https://news.example.com/apple-2023-sales-recap",
                title="Apple 2023 Sales Recap",
                snippet="Apple total net sales in 2023 were about $383 billion per Form 10-K.",
            ),
        ],
    )
    assert "sec.gov" in sec[0].url
