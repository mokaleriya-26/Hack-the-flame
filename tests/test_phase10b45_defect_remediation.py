"""Phase 10B.45 regression tests for the five pipeline defects identified in Phase 10B.44."""

from __future__ import annotations

import asyncio
from pathlib import Path

import httpx

from app.api.schemas import InspectRequest
from app.core.content_extractor import StructuredContentExtractor
from app.core.query_planner import LightweightQueryPlanner
from app.core.query_processor import SmartQueryProcessor
from app.core.ranking_engine import BM25RankingEngine
from app.core.search_engine import CandidateDocument, CompositeSearchEngine, SearchProvider
from app.core.security_filter import PromptInjectionFilter
from app.core.version_tracker import PageVersionTracker
from app.core.webpage_fetcher import FetchedPage, SafeWebpageFetcher
from app.services.inspect_service import InspectService
from app.utils.page_cache import SQLitePageCache
from app.utils.safe_http import SafeHttpClient


def test_challenge_and_403_interstitials_return_empty_outline_and_bypass_cache(tmp_path: Path) -> None:
    cf_html = "<html><head><title>Just a moment...</title></head><body>Enable JavaScript and cookies to continue<script>window._cf_chl_opt={};</script></body></html>"
    restricted_html = "<html><head><title>403 &gt; Access Temporarily Restricted</title></head><body>Our security systems detected unusually high request activity from your connection.</body></html>"
    normal_html = "<html><body><h1>Genuine Article</h1><p>This is genuine public content with sufficient detail for extraction and verification.</p></body></html>"

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/cf":
            return httpx.Response(200, headers={"Content-Type": "text/html"}, text=cf_html)
        if request.url.path == "/403":
            return httpx.Response(403, headers={"Content-Type": "text/html"}, text=restricted_html)
        return httpx.Response(200, headers={"Content-Type": "text/html"}, text=normal_html)

    db = tmp_path / "challenge.db"
    cache = SQLitePageCache(db, enabled=True, ttl_seconds=300)
    fetcher = SafeWebpageFetcher(
        http_client=SafeHttpClient(resolve_dns=False, transport=httpx.MockTransport(handler)),
        cache=cache,
    )
    insp = InspectService(
        fetcher=fetcher,
        extractor=StructuredContentExtractor(),
        security_filter=PromptInjectionFilter(),
        page_cache=cache,
        version_tracker=PageVersionTracker(db, enabled=True),
    )

    r_cf = asyncio.run(insp.inspect(InspectRequest(url="https://example.org/cf", query="test")))
    assert r_cf.outline == []
    assert any(w.code == "login_required" for w in r_cf.warnings)
    assert cache.get_page("https://example.org/cf") is None

    r_403 = asyncio.run(insp.inspect(InspectRequest(url="https://example.org/403", query="test")))
    assert r_403.outline == []
    assert any(w.code == "login_required" for w in r_403.warnings)

    r_ok = asyncio.run(insp.inspect(InspectRequest(url="https://example.org/ok", query="genuine content")))
    assert len(r_ok.outline) >= 1


def test_authoritative_sources_outrank_aggregators_and_blogs() -> None:
    qp = SmartQueryProcessor()
    ranker = BM25RankingEngine()

    # 1. SEC vs Macroaxis
    pq_sec = qp.process("Net property, plant and equipment in Boeing's 2018 10-K")
    ranked_sec = ranker.rank(
        pq_sec,
        [
            CandidateDocument(
                url="https://www.macroaxis.com/financial-statements/BA/Property-Plant-And-Equipment-Net",
                title="Boeing (BA) Property Plant And Equipment Net | Macroaxis",
                snippet="Net property, plant and equipment in Boeing 2018 10-K.",
                origin="tavily",
            ),
            CandidateDocument(
                url="https://www.sec.gov/Archives/edgar/data/12927/000001292719000010/a201812dec3110k.htm",
                title="BOEING CO (BA), 10-K, period ended 2018-12-31",
                snippet="Boeing 2018 Form 10-K consolidated statements property plant and equipment.",
                origin="sec_edgar",
            ),
        ],
    )
    assert "sec.gov" in ranked_sec[0].url

    # 2. Go official release page vs unrelated Go blog & forum
    pq_go = qp.process("First stable releases of the two newest Go feature series")
    ranked_go = ranker.rank(
        pq_go,
        [
            CandidateDocument(
                url="https://forum.opnsense.org/index.php?topic=7560.0",
                title="Rolling Updates / Releases versus Stable Release?",
                snippet="Stable releases of the newest feature series.",
                origin="tavily",
            ),
            CandidateDocument(
                url="https://go.dev/doc/devel/release",
                title="Release History - The Go Programming Language",
                snippet="Go release history and stable releases for each feature series.",
                origin="tavily",
            ),
        ],
    )
    assert "go.dev/doc/devel/release" in ranked_go[0].url

    # 3. Cornell LII vs unrelated legal blog
    pq_law = qp.process("Brown v. Board of Education holding separate educational facilities")
    ranked_law = ranker.rank(
        pq_law,
        [
            CandidateDocument(
                url="https://legalblog.example.com/brown-summary",
                title="Brown v. Board of Education Summary",
                snippet="Brown v. Board of Education holding separate educational facilities.",
                origin="tavily",
            ),
            CandidateDocument(
                url="https://www.law.cornell.edu/supremecourt/text/347/483",
                title="Brown v. Board of Education | 347 U.S. 483",
                snippet="Separate educational facilities are inherently unequal.",
                origin="tavily",
            ),
        ],
    )
    assert "law.cornell.edu" in ranked_law[0].url


def test_balance_sheet_table_outranks_cash_flow_and_fair_value_notes() -> None:
    html = """<!doctype html><html><body>
    <table><thead><tr><th>(Dollars in millions)</th><th>2018</th><th>2017</th></tr></thead>
    <tbody>
      <tr><td>Cash flows – operating activities:</td><td></td><td></td></tr>
      <tr><td>Net earnings</td><td>$ 10,460</td><td>$ 8,458</td></tr>
      <tr><td>Depreciation and amortization</td><td>2,114</td><td>2,047</td></tr>
    </tbody></table>
    <table><thead><tr><th>Note 18</th><th>2018 Fair Value</th><th>2018 Total Losses</th></tr></thead>
    <tbody>
      <tr><td>Property, plant and equipment</td><td>44</td><td>(4)</td></tr>
    </tbody></table>
    <table><thead><tr><th>Consolidated Statements of Financial Position</th><th>2018</th><th>2017</th></tr></thead>
    <tbody>
      <tr><td>Total current assets</td><td>$ 87,830</td><td>$ 85,194</td></tr>
      <tr><td>Property, plant and equipment, net</td><td>$ 12,645</td><td>$ 12,672</td></tr>
      <tr><td>Total assets</td><td>$ 117,359</td><td>$ 112,362</td></tr>
    </tbody></table>
    </body></html>"""
    page = FetchedPage(
        url="https://www.sec.gov/Archives/edgar/data/12927/000001292719000010/a201812dec3110k.htm",
        final_url="https://www.sec.gov/Archives/edgar/data/12927/000001292719000010/a201812dec3110k.htm",
        status_code=200,
        content_type="text/html",
        body=html.encode("utf-8"),
    )
    ext = StructuredContentExtractor()
    slices, _, _ = ext.extract_all(page)
    outline = ext.rank_slices(slices, "Net property, plant and equipment in Boeing's 2018 10-K", compact=True)
    opened = ext.extract_slice(page, outline[0].slice_id)
    assert opened is not None and "12,645" in opened.content


def test_multihop_subquery_metadata_and_harvard_university_disambiguation() -> None:
    qp = SmartQueryProcessor()
    planner = LightweightQueryPlanner(max_subqueries=2)
    plan = planner.plan(qp.process("Harvard's age when BC's longest river namesake was born"))
    assert plan.is_multi_hop
    assert any("harvard university founded" in sq.query.lower() for sq in plan.subqueries)

    class MockMHProvider(SearchProvider):
        name = "mock"

        async def search(self, query: str, *, limit: int, account=None):
            return [
                CandidateDocument(
                    url=f"https://example.org/{abs(hash(query)) % 1000}",
                    title=f"Result for {query}",
                    snippet=query,
                    origin="mock",
                )
            ]

    engine = CompositeSearchEngine(
        http_client=SafeHttpClient(resolve_dns=False),
        fallback_providers=[MockMHProvider()],
        multihop_enabled=True,
        multihop_max_subqueries=2,
    )
    pool = asyncio.run(engine.search(qp.process("Harvard's age when BC's longest river namesake was born")))
    assert any(isinstance(c.metadata, dict) and "subquery" in c.metadata for c in pool)


def test_role_based_mobile_kitchen_differentiation() -> None:
    qp = SmartQueryProcessor()
    ranker = BM25RankingEngine()
    cands = [
        CandidateDocument(
            url="https://example.org/disaster-emergency-mobile-kitchen",
            title="Emergency Mobile Kitchen for Disaster Relief Deployment",
            snippet="Rapid deployment mobile kitchen for emergency disaster response and field capacity.",
            origin="tavily",
        ),
        CandidateDocument(
            url="https://example.org/festival-catering-mobile-kitchen",
            title="Event & Festival Catering Mobile Kitchen Rentals",
            snippet="Mobile kitchen for outdoor festival food service, catering, and vendor logistics.",
            origin="tavily",
        ),
        CandidateDocument(
            url="https://example.org/local-health-permits-mobile-kitchen",
            title="Mobile Kitchen Permits, Public Health Codes & Safety Regulations",
            snippet="Municipal permits, public health inspection, and fire safety code compliance.",
            origin="tavily",
        ),
    ]
    top_disaster = ranker.rank(qp.process("What is a mobile kitchen", role="disaster_relief_coordinator"), cands)[0].url
    top_festival = ranker.rank(qp.process("What is a mobile kitchen", role="festival_planner"), cands)[0].url
    top_official = ranker.rank(qp.process("What is a mobile kitchen", role="local_official"), cands)[0].url
    assert len({top_disaster, top_festival, top_official}) == 3
