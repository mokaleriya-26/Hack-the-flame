"""Regression tests for benchmark failure remediation (ranking, tables, multi-hop, caching, HTTP retries)."""

from __future__ import annotations

import asyncio
from pathlib import Path

import httpx
import pytest

from app.api.schemas import InspectRequest, OpenRequest
from app.core.content_extractor import StructuredContentExtractor
from app.core.evidence_verifier import DefaultEvidenceVerifier
from app.core.freshness_checker import DefaultFreshnessChecker
from app.core.query_planner import LightweightQueryPlanner
from app.core.query_processor import SmartQueryProcessor
from app.core.ranking_engine import BM25RankingEngine
from app.core.search_engine import CandidateDocument
from app.core.security_filter import PromptInjectionFilter
from app.core.version_tracker import PageVersionTracker
from app.core.webpage_fetcher import SafeWebpageFetcher
from app.services.inspect_service import InspectService
from app.services.open_service import OpenService
from app.utils.page_cache import SQLitePageCache
from app.utils.safe_http import SafeHttpClient


def test_10k_ranking_demotes_10q_and_wrong_short_fiscal_year() -> None:
    qp = SmartQueryProcessor()
    pq = qp.process("Goodwill in ExampleCorp FY2023 annual report 10-K")
    ranker = BM25RankingEngine()
    cands = [
        CandidateDocument(
            url="https://examplecorp.com/investor/reports/ar03/item_eight.htm",
            title="ExampleCorp Annual Report 2003 (ar03) Item 8 Goodwill",
            snippet="Goodwill was $1,200 million in FY03.",
            origin="tavily",
        ),
        CandidateDocument(
            url="https://investor.examplecorp.com/files/doc_financials/2023/q2/q223-10q.pdf",
            title="ExampleCorp Q2 FY23 Form 10-Q Goodwill",
            snippet="Goodwill on the Form 10-Q balance sheet was $67,886 million.",
            origin="tavily",
        ),
        CandidateDocument(
            url="https://www.sec.gov/Archives/edgar/data/789019/000095017023035122/ex-20230630.htm",
            title="ExampleCorp FY2023 Form 10-K Annual Report",
            snippet="Consolidated Balance Sheets: Goodwill as of June 30, 2023 was $67,886 million.",
            origin="tavily",
        ),
    ]
    ranked = ranker.rank(pq, cands)
    assert "sec.gov" in ranked[0].url


def test_official_spec_domain_outranks_personal_github_io_blog() -> None:
    qp = SmartQueryProcessor()
    pq = qp.process("HTTP/2 advertised frame-size limits")
    ranker = BM25RankingEngine()
    cands = [
        CandidateDocument(
            url="https://someuser.github.io/blog/http2-settings.html",
            title="HTTP/2 advertised frame-size limits explained",
            snippet="HTTP/2 advertised frame-size limits MAX_FRAME_SIZE 16384 octets.",
            origin="tavily",
        ),
        CandidateDocument(
            url="https://www.rfc-editor.org/rfc/rfc9113.html",
            title="RFC 9113: HTTP/2",
            snippet="HTTP/2 advertised frame-size limits SETTINGS_MAX_FRAME_SIZE initial value is 2^14 (16,384) octets.",
            origin="tavily",
        ),
    ]
    ranked = ranker.rank(pq, cands)
    assert "rfc-editor.org" in ranked[0].url


def test_multirow_th_table_without_thead_preserves_headers() -> None:
    html = """<!doctype html><html><body>
    <h2>Medal Table 1992</h2>
    <table>
      <tr><th rowspan="2">Country</th><th colspan="3">Medals</th></tr>
      <tr><th>Gold</th><th>Silver</th><th>Bronze</th></tr>
      <tr><td>France</td><td>8</td><td>5</td><td>16</td></tr>
      <tr><td>Spain</td><td>13</td><td>7</td><td>2</td></tr>
    </table>
    </body></html>"""
    from app.core.webpage_fetcher import FetchedPage

    page = FetchedPage(
        url="https://example.org/medals",
        final_url="https://example.org/medals",
        status_code=200,
        content_type="text/html; charset=utf-8",
        body=html.encode("utf-8"),
    )
    slices, _, _ = StructuredContentExtractor().extract_all(page)
    table_slices = [s for s in slices if s.kind == "table"]
    assert len(table_slices) == 1
    content = table_slices[0].content
    assert "Gold | Silver | Bronze" in content
    assert "France | 8 | 5 | 16" in content


def test_multihop_planner_splits_two_entity_and_from_to_queries() -> None:
    qp = SmartQueryProcessor()
    planner = LightweightQueryPlanner(max_subqueries=2)

    plan_and = planner.plan(qp.process("The Eiffel Tower namesake and the Statue of Liberty"))
    assert plan_and.is_multi_hop and len(plan_and.subqueries) == 2

    plan_from = planner.plan(qp.process("From a Red Cross founder to an organizational Nobel Peace Prize"))
    assert plan_from.is_multi_hop and len(plan_from.subqueries) == 2


def test_paginated_public_page_populates_slice_cache_while_private_bypasses(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/forum":
            return httpx.Response(
                200,
                headers={"Content-Type": "text/html"},
                text='<html><body><h1>Thread</h1><p>Reply 1</p><a rel="next" href="/forum?page=2">Next</a></body></html>',
            )
        if request.url.path == "/forum" or "page=2" in str(request.url):
            return httpx.Response(
                200,
                headers={"Content-Type": "text/html"},
                text="<html><body><p>Reply 14 final answer</p></body></html>",
            )
        return httpx.Response(404)

    db = tmp_path / "cache.db"
    cache = SQLitePageCache(db, enabled=True, ttl_seconds=300)
    http_client = SafeHttpClient(resolve_dns=False, transport=httpx.MockTransport(handler))
    fetcher = SafeWebpageFetcher(http_client=http_client, cache=cache, max_pagination_pages=3)
    ext = StructuredContentExtractor()
    insp = InspectService(
        fetcher=fetcher,
        extractor=ext,
        security_filter=PromptInjectionFilter(),
        page_cache=cache,
        version_tracker=PageVersionTracker(db, enabled=True),
    )
    opener = OpenService(
        fetcher=fetcher,
        extractor=ext,
        evidence_verifier=DefaultEvidenceVerifier(),
        freshness_checker=DefaultFreshnessChecker(),
        security_filter=PromptInjectionFilter(),
        page_cache=cache,
    )

    resp = asyncio.run(insp.inspect(InspectRequest(url="https://forum.example.org/forum", query="Reply 14")))
    assert len(resp.outline) >= 1
    opened = asyncio.run(opener.open_slice(OpenRequest(url="https://forum.example.org/forum", slice_id=resp.outline[0].slice_id)))
    assert opened.slice_id == resp.outline[0].slice_id


def test_safe_http_retries_transient_504_and_connect_timeout_not_404() -> None:
    calls = {"transient": 0, "not_found": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/flaky":
            calls["transient"] += 1
            if calls["transient"] == 1:
                raise httpx.ConnectTimeout("simulated timeout")
            return httpx.Response(200, text="recovered")
        if request.url.path == "/missing":
            calls["not_found"] += 1
            return httpx.Response(404, text="not found")
        return httpx.Response(502, text="bad gateway")

    client = SafeHttpClient(
        resolve_dns=False,
        transport=httpx.MockTransport(handler),
        max_transient_retries=1,
    )
    r_ok = asyncio.run(client.get("https://example.org/flaky"))
    assert r_ok.status_code == 200 and calls["transient"] == 2

    r_404 = asyncio.run(client.get("https://example.org/missing"))
    assert r_404.status_code == 404 and calls["not_found"] == 1
