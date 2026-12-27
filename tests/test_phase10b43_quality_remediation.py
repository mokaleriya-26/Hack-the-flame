"""Phase 10B.43 regression tests for tracing, SEC XBRL, legal syllabus, releases, multi-hop, roles, and Cloudflare."""

from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path

import httpx

from app.core.browser_manager import PlaywrightBrowserManager
from app.core.content_extractor import StructuredContentExtractor
from app.core.query_planner import LightweightQueryPlanner
from app.core.query_processor import SmartQueryProcessor
from app.core.ranking_engine import BM25RankingEngine
from app.core.search_engine import CandidateDocument
from app.core.sec_edgar import SecEdgarSearchProvider, extract_xbrl_company_facts
from app.core.webpage_fetcher import FetchedPage, SafeWebpageFetcher, detect_challenge_or_error_page
from app.utils.evidence_tracer import reset_trace_context, set_trace_context, trace_event
from app.utils.page_cache import SQLitePageCache
from app.utils.safe_http import SafeHttpClient


def test_evidence_tracer_emits_request_id_and_strips_secrets() -> None:
    import io

    buf = io.StringIO()
    handler = logging.StreamHandler(buf)
    trace_logger = logging.getLogger("flame.trace")
    trace_logger.addHandler(handler)
    tokens = set_trace_context("req123abc", enabled=True)
    try:
        trace_event(
            "/find",
            "completed",
            original_query="test query",
            api_key="SECRET_KEY_SHOULD_NOT_APPEAR",
            cookie="sid=SECRET_COOKIE",
            ranked_urls=[{"url": "https://example.org", "score": 0.9}],
        )
    finally:
        reset_trace_context(tokens)
        trace_logger.removeHandler(handler)

    combined = buf.getvalue()
    assert "req123abc" in combined
    assert "SECRET_KEY_SHOULD_NOT_APPEAR" not in combined
    assert "SECRET_COOKIE" not in combined


def test_sec_xbrl_company_facts_and_efts_discovery() -> None:
    sample_facts = {
        "cik": 320193,
        "entityName": "Apple Inc.",
        "facts": {
            "us-gaap": {
                "PropertyPlantAndEquipmentNet": {
                    "label": "Property, Plant and Equipment, Net",
                    "units": {
                        "USD": [
                            {"val": 43666000000, "fy": 2023, "fp": "FY", "form": "10-K", "start": "2022-10-01", "end": "2023-09-30", "filed": "2023-11-03", "accn": "0000320193-23-000106"},
                            {"val": 41000000000, "fy": 2023, "fp": "Q2", "form": "10-Q", "end": "2023-04-01", "filed": "2023-05-05", "accn": "0000320193-23-000064"},
                        ]
                    },
                }
            }
        },
    }
    recs = extract_xbrl_company_facts(
        sample_facts,
        concept_query="Property, plant and equipment, net",
        fiscal_year=2023,
        form_type="10-K",
    )
    assert len(recs) == 1
    assert recs[0].value == 43666000000
    assert recs[0].unit == "USD"
    assert recs[0].form == "10-K" and recs[0].fiscal_year == 2023

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "hits": {
                    "hits": [
                        {
                            "_id": "0000320193-23-000106:aapl-20230930.htm",
                            "_source": {
                                "ciks": ["0000320193"],
                                "adsh": "0000320193-23-000106",
                                "form": "10-K",
                                "file_date": "2023-11-03",
                                "period_ending": "2023-09-30",
                                "display_names": ["Apple Inc."],
                            },
                        }
                    ]
                }
            },
        )

    client = SafeHttpClient(resolve_dns=False, transport=httpx.MockTransport(handler))
    provider = SecEdgarSearchProvider(client)
    cands = asyncio.run(provider.search("Property, plant and equipment, net in Apple Inc.'s FY2023 10-K", limit=3))
    assert len(cands) == 1
    assert cands[0].url == "https://www.sec.gov/Archives/edgar/data/320193/000032019323000106/aapl-20230930.htm"


def test_legal_official_syllabus_with_holding_not_demoted_below_background() -> None:
    html = """<!doctype html><html><body>
    <h1>Miranda v. Arizona, 384 U.S. 436 (1966)</h1>
    <h2>Syllabus</h2>
    <p>Held: The prosecution may not use statements stemming from custodial interrogation unless it demonstrates the use of procedural safeguards effective to secure the privilege against self-incrimination.</p>
    <h2>Factual Background</h2>
    <p>The petitioner was arrested at his home and taken to a police station for questioning in a lineup.</p>
    </body></html>"""
    page = FetchedPage(
        url="https://law.cornell.edu/supremecourt/text/384/436",
        final_url="https://law.cornell.edu/supremecourt/text/384/436",
        status_code=200,
        content_type="text/html",
        body=html.encode("utf-8"),
    )
    ext = StructuredContentExtractor()
    slices, _, _ = ext.extract_all(page)
    outline = ext.rank_slices(slices, "Miranda v. Arizona holding procedural safeguards", compact=True)
    assert "syllabus" in outline[0].slice_id


def test_release_index_outranks_eol_announcement() -> None:
    qp = SmartQueryProcessor()
    pq = qp.process("Initial releases of the two newest Ruby 3.x series")
    ranker = BM25RankingEngine()
    cands = [
        CandidateDocument(
            url="https://www.ruby-lang.org/en/news/2019/03/31/support-of-ruby-2-3-has-ended/",
            title="Support of Ruby 2.3 has ended",
            snippet="Ruby 2.3 release series support has ended.",
            published_date="2019-03-31",
            origin="tavily",
        ),
        CandidateDocument(
            url="https://www.ruby-lang.org/en/downloads/releases/",
            title="Ruby Releases",
            snippet="Initial releases of Ruby 3.4.0, Ruby 3.3.0, and release dates.",
            published_date="2025-12-25",
            origin="tavily",
        ),
    ]
    ranked = ranker.rank(pq, cands)
    assert "/downloads/releases" in ranked[0].url


def test_multihop_planner_splits_when_clause_and_role_perspectives_preserved() -> None:
    qp = SmartQueryProcessor()
    planner = LightweightQueryPlanner(max_subqueries=2)
    plan = planner.plan(qp.process("Harvard's age when BC's longest river namesake was born"))
    assert plan.is_multi_hop and len(plan.subqueries) == 2

    html = """<!doctype html><html><body>
    <h2>Overview</h2><p>Serverless compute platform overview.</p>
    <h2>Pricing and Billing</h2><p>Requests cost $0.20 per million and GB-seconds billing applies.</p>
    <h2>Runtime Limits</h2><p>Maximum timeout is 15 minutes and memory up to 10 GB.</p>
    <h2>Security and Isolation</h2><p>Each execution runs in an isolated microVM sandbox with IAM controls.</p>
    </body></html>"""
    page = FetchedPage(
        url="https://docs.example.org/serverless",
        final_url="https://docs.example.org/serverless",
        status_code=200,
        content_type="text/html",
        body=html.encode("utf-8"),
    )
    ext = StructuredContentExtractor()
    slices, _, _ = ext.extract_all(page)
    outline = ext.rank_slices(slices, "Serverless evidence for finance, engineering and security", max_outline=3, compact=True)
    titles = " ".join(o.title.lower() for o in outline)
    assert "pricing" in titles and "limits" in titles and "security" in titles


def test_cloudflare_challenge_detected_and_not_cached(tmp_path: Path) -> None:
    cf_html = "<html><head><title>Just a moment...</title></head><body><div id='cf-wrapper'>Enable JavaScript and cookies to continue</div><script>window._cf_chl_opt={};</script></body></html>"
    assert detect_challenge_or_error_page(cf_html, 200) == "cloudflare_challenge"

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, headers={"Content-Type": "text/html"}, text=cf_html)

    db = tmp_path / "cf_cache.db"
    cache = SQLitePageCache(db, enabled=True, ttl_seconds=300)
    fetcher = SafeWebpageFetcher(
        http_client=SafeHttpClient(resolve_dns=False, transport=httpx.MockTransport(handler)),
        cache=cache,
    )
    page = asyncio.run(fetcher.fetch("https://blocked.example.org/report"))
    assert page.forbids_shared_cache is True
    assert cache.get_page("https://blocked.example.org/report") is None
    bm = PlaywrightBrowserManager(max_concurrent=2)
    assert bm._semaphore._value == 2
