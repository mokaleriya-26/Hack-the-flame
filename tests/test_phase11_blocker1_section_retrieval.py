"""Phase 11 — Blocker 1 intelligent section-level retrieval & token-reduction tests."""

from __future__ import annotations

import asyncio
from pathlib import Path

import httpx
from bs4 import BeautifulSoup
from fastapi.testclient import TestClient

from app.api.schemas import InspectRequest, OpenRequest
from app.config import Settings
from app.core.content_extractor import StructuredContentExtractor
from app.core.evidence_verifier import DefaultEvidenceVerifier
from app.core.freshness_checker import DefaultFreshnessChecker
from app.core.security_filter import PromptInjectionFilter
from app.core.version_tracker import PageVersionTracker
from app.core.webpage_fetcher import FetchedPage, SafeWebpageFetcher
from app.main import create_app
from app.services.inspect_service import InspectService
from app.services.open_service import OpenService
from app.utils.limits import estimate_tokens
from app.utils.page_cache import SQLitePageCache
from app.utils.safe_http import SafeHttpClient


def _full_page_tokens(html: str) -> int:
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style"]):
        tag.decompose()
    return estimate_tokens(soup.get_text(" ", strip=True))


def _reduction_pct(full_tokens: int, retrieved_tokens: int) -> float:
    return ((full_tokens - retrieved_tokens) / full_tokens) * 100.0


def _long_filler_sections(count: int, *, topic: str = "general infrastructure") -> str:
    parts: list[str] = []
    para = (
        f"Organizations operating distributed {topic} workloads maintain routine operational logs, "
        "capacity planning worksheets, regional failover checklists, and quarterly hardware inventories "
        "across multiple availability zones to ensure predictable service delivery and audit readiness. "
    ) * 4
    for idx in range(1, count + 1):
        parts.append(f"<section><h2>Operational Appendix {idx}</h2><p>{para}</p><p>{para}</p></section>")
    return "\n".join(parts)


def _run_inspect_open(tmp_path: Path, url: str, html: str, query: str, *, open_top_k: int = 1):
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, headers={"Content-Type": "text/html; charset=utf-8"}, text=html)

    db = tmp_path / "p11.db"
    cache = SQLitePageCache(db, enabled=True, ttl_seconds=300)
    fetcher = SafeWebpageFetcher(
        http_client=SafeHttpClient(resolve_dns=False, transport=httpx.MockTransport(handler)),
        cache=cache,
    )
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
    outline_resp = asyncio.run(insp.inspect(InspectRequest(url=url, query=query)))
    opened = [
        asyncio.run(opener.open_slice(OpenRequest(url=url, slice_id=item.slice_id), query=query))
        for item in outline_resp.outline[:open_top_k]
    ]
    return outline_resp, opened


# 1. Long webpage containing one requested fact (>= 40,000-token scale realistic document)
def test_1_long_webpage_single_requested_fact(tmp_path: Path) -> None:
    html = (
        "<!doctype html><html><body><main><h1>Enterprise Platform Manual</h1>"
        + _long_filler_sections(120, topic="cloud compute")
        + "<section><h2>Webhook Payload Retention Policy</h2>"
        "<p>Standard webhook delivery logs are retained for exactly 14 days in encrypted regional storage, "
        "after which expired payload metadata is purged automatically at 02:00 UTC.</p></section>"
        + _long_filler_sections(40, topic="archive compliance")
        + "</main></body></html>"
    )
    full_tok = _full_page_tokens(html)
    assert full_tok >= 35_000
    outline, opened = _run_inspect_open(
        tmp_path, "https://docs.example.org/manual", html, "How many days are webhook delivery logs retained?"
    )
    assert len(outline.outline) <= 12
    ret_tok = estimate_tokens(opened[0].content)
    red = _reduction_pct(full_tok, ret_tok)
    print(f"[T1] full={full_tok} retrieved={ret_tok} reduction={red:.2f}%")
    assert "14 days" in opened[0].content and "02:00 UTC" in opened[0].content
    assert red >= 70.0


# 2. Long page containing multiple relevant sections
def test_2_long_page_multiple_relevant_sections(tmp_path: Path) -> None:
    html = (
        "<!doctype html><html><body><main><h1>Transit Authority Operations</h1>"
        + _long_filler_sections(60, topic="fleet maintenance")
        + "<section><h2>Weekend Ferry Fare Schedule</h2><p>Adult round-trip weekend fare is $18.50 per passenger.</p></section>"
        + _long_filler_sections(30, topic="terminal signage")
        + "<section><h2>Weekend Departure Terminal Gate</h2><p>All weekend ferries depart from Pier 4 North Slip every 45 minutes.</p></section>"
        + _long_filler_sections(30, topic="ticketing kiosks")
        + "</main></body></html>"
    )
    full_tok = _full_page_tokens(html)
    outline, opened = _run_inspect_open(
        tmp_path, "https://transit.example.org/guide", html, "Weekend ferry fare and departure terminal gate", open_top_k=2
    )
    combined = "\n".join(o.content for o in opened)
    ret_tok = estimate_tokens(combined)
    red = _reduction_pct(full_tok, ret_tok)
    print(f"[T2] full={full_tok} retrieved={ret_tok} reduction={red:.2f}%")
    assert "$18.50" in combined and "Pier 4 North Slip" in combined
    assert red >= 70.0


# 3. Page with irrelevant navigation and footer content
def test_3_strips_navigation_and_footer_boilerplate(tmp_path: Path) -> None:
    nav_links = " ".join(f"<a href='/p{i}'>Menu Item {i}</a>" for i in range(400))
    footer_links = " ".join(f"<span>Legal Notice {i} Terms Privacy Cookie Policy</span>" for i in range(300))
    html = (
        f"<!doctype html><html><body><header><nav>{nav_links}</nav></header>"
        "<main><h1>API Rate Limits</h1>"
        "<section><h2>Burst Quota</h2><p>Authenticated clients may burst up to 250 requests per second before HTTP 429 throttling applies.</p></section>"
        f"</main><footer>{footer_links}</footer></body></html>"
    )
    full_tok = _full_page_tokens(html)
    outline, opened = _run_inspect_open(
        tmp_path, "https://api.example.org/limits", html, "What is the burst quota before HTTP 429 throttling?"
    )
    ret_tok = estimate_tokens(opened[0].content)
    red = _reduction_pct(full_tok, ret_tok)
    print(f"[T3] full={full_tok} retrieved={ret_tok} reduction={red:.2f}%")
    assert "250 requests per second" in opened[0].content
    assert "Menu Item 1" not in opened[0].content
    assert "Legal Notice 1" not in opened[0].content
    assert red >= 70.0


# 4. Page with important information in a table
def test_4_long_page_important_information_in_table(tmp_path: Path) -> None:
    html = (
        "<!doctype html><html><body><main><h1>Annual Resource Report</h1>"
        + _long_filler_sections(60, topic="regional budgeting")
        + "<h2>Regional Water Reservoir Capacities</h2>"
        "<table><thead><tr><th>Reservoir</th><th>Capacity (Megaliters)</th><th>Status</th></tr></thead>"
        "<tbody><tr><td>Cedar Basin</td><td>42,800</td><td>Normal</td></tr>"
        "<tr><td>Pine Ridge</td><td>19,450</td><td>Advisory</td></tr></tbody></table>"
        + _long_filler_sections(30, topic="sensor calibration")
        + "</main></body></html>"
    )
    full_tok = _full_page_tokens(html)
    outline, opened = _run_inspect_open(
        tmp_path, "https://water.example.org/report", html, "Cedar Basin reservoir capacity in megaliters"
    )
    assert opened[0].kind == "table"
    ret_tok = estimate_tokens(opened[0].content)
    red = _reduction_pct(full_tok, ret_tok)
    print(f"[T4] full={full_tok} retrieved={ret_tok} reduction={red:.2f}%")
    assert "Cedar Basin" in opened[0].content and "42,800" in opened[0].content
    assert red >= 70.0


# 5. Page with code blocks and technical documentation
def test_5_code_blocks_and_technical_documentation(tmp_path: Path) -> None:
    html = (
        "<!doctype html><html><body><main><h1>Async SDK Reference</h1>"
        + _long_filler_sections(50, topic="transport pooling")
        + "<section><h2>Configuring Retry Backoff</h2>"
        "<p>Pass max_retries=3 and backoff_factor=0.5 to ClientConfig:</p>"
        "<pre><code>cfg = ClientConfig(\n    max_retries=3,\n    backoff_factor=0.5,\n)</code></pre></section>"
        + _long_filler_sections(30, topic="metrics export")
        + "</main></body></html>"
    )
    full_tok = _full_page_tokens(html)
    outline, opened = _run_inspect_open(
        tmp_path, "https://sdk.example.org/docs", html, "How to configure max_retries and backoff_factor in ClientConfig"
    )
    ret_tok = estimate_tokens(opened[0].content)
    red = _reduction_pct(full_tok, ret_tok)
    print(f"[T5] full={full_tok} retrieved={ret_tok} reduction={red:.2f}%")
    assert "max_retries=3" in opened[0].content and "backoff_factor=0.5" in opened[0].content
    assert "```" in opened[0].content and "\n" in opened[0].content
    assert red >= 70.0


# 6. Page where the relevant fact spans two paragraphs
def test_6_fact_spanning_two_paragraphs_preserved_together(tmp_path: Path) -> None:
    html = (
        "<!doctype html><html><body><main><h1>Grant Guidelines</h1>"
        + _long_filler_sections(50, topic="grant administration")
        + "<section><h2>Eligibility Threshold and Deadline</h2>"
        "<p>Municipalities with populations under 25,000 residents qualify for Tier-A matching grants up to $150,000.</p>"
        "<p>Applications for Tier-A funding must be submitted by 2026-11-15 to receive priority review.</p></section>"
        + _long_filler_sections(30, topic="audit forms")
        + "</main></body></html>"
    )
    full_tok = _full_page_tokens(html)
    outline, opened = _run_inspect_open(
        tmp_path, "https://grants.example.org/rules", html, "Tier-A matching grant limit and submission deadline"
    )
    ret_tok = estimate_tokens(opened[0].content)
    red = _reduction_pct(full_tok, ret_tok)
    print(f"[T6] full={full_tok} retrieved={ret_tok} reduction={red:.2f}%")
    assert "$150,000" in opened[0].content and "2026-11-15" in opened[0].content
    assert red >= 70.0


# 7. Invalid slice ID -> strict 404 not_found, NEVER entire-page fallback
def test_7_invalid_slice_id_returns_404_never_full_page(tmp_path: Path) -> None:
    settings = Settings(
        cache_db_path=tmp_path / "inv.db",
        data_dir=tmp_path,
        allow_private_network_urls=True,
    )
    app = create_app(settings)
    with TestClient(app) as client:
        # Mock SafeWebpageFetcher by calling OpenService or checking route contract validation on invalid slice
        from app.api.dependencies import get_open_service
        from app.services.exceptions import SliceNotFoundError

        class FakeFetcher:
            async def fetch(self, url: str, account=None, timeout_seconds=None):
                return FetchedPage(
                    url=url,
                    final_url=url,
                    status_code=200,
                    content_type="text/html",
                    body=b"<html><body><h1>Title</h1><p>Actual content paragraph.</p></body></html>",
                )

        svc = OpenService(
            fetcher=FakeFetcher(),
            extractor=StructuredContentExtractor(),
            evidence_verifier=DefaultEvidenceVerifier(),
            freshness_checker=DefaultFreshnessChecker(),
            security_filter=PromptInjectionFilter(),
        )
        app.dependency_overrides[get_open_service] = lambda: svc
        r = client.post(
            "/open",
            json={"contract": "agent-search/1", "url": "https://example.org/doc", "slice_id": "nonexistent-slice-999"},
        )
        assert r.status_code == 404
        assert r.json()["error"]["code"] == "not_found"


# 8. Empty extraction result -> clean empty outline with warning
def test_8_empty_extraction_result_returns_clean_warning(tmp_path: Path) -> None:
    html = "<!doctype html><html><body><script>var x = 1;</script><style>body{}</style></body></html>"
    outline, opened = _run_inspect_open(tmp_path, "https://empty.example.org/", html, "anything", open_top_k=0)
    assert outline.outline == []
    assert len(outline.warnings) >= 1


# 9. Page containing misleading keyword matches
def test_9_misleading_keyword_stuffing_loses_to_exact_evidence(tmp_path: Path) -> None:
    stuffed = " ".join(["backup"] * 25)
    html = (
        "<!doctype html><html><body><main><h1>Storage Guide</h1>"
        + _long_filler_sections(40, topic="storage hardware")
        + f"<section><h2>General Overview</h2><p>{stuffed} procedures are important for teams.</p></section>"
        + "<section><h2>Immutable Snapshot Retention</h2>"
        "<p>Automated immutable backup snapshots are encrypted with AES-256 and retained for 90 days.</p></section>"
        + _long_filler_sections(30, topic="cold storage")
        + "</main></body></html>"
    )
    full_tok = _full_page_tokens(html)
    outline, opened = _run_inspect_open(
        tmp_path, "https://storage.example.org/guide", html, "How many days are immutable backup snapshots retained?"
    )
    ret_tok = estimate_tokens(opened[0].content)
    red = _reduction_pct(full_tok, ret_tok)
    print(f"[T9] full={full_tok} retrieved={ret_tok} reduction={red:.2f}%")
    assert "90 days" in opened[0].content and "AES-256" in opened[0].content
    assert red >= 70.0


# 10. Page where reducing tokens would otherwise remove necessary supporting evidence
def test_10_preserves_necessary_supporting_evidence_under_compression(tmp_path: Path) -> None:
    html = (
        "<!doctype html><html><body><main><h1>Safety Bulletin</h1>"
        + _long_filler_sections(50, topic="packaging logistics")
        + "<section><h2>Recall Notice — Model X200</h2>"
        "<p>Manufacturer: Apex Appliances. Recall Date: 2026-08-10. Affected Lot: Lot BW-2316.</p>"
        "<p>Reason: Thermal fuse may fail under continuous load. Corrective Action: Free replacement unit via authorized dealers.</p></section>"
        + _long_filler_sections(30, topic="shipping manifests")
        + "</main></body></html>"
    )
    full_tok = _full_page_tokens(html)
    outline, opened = _run_inspect_open(
        tmp_path, "https://safety.example.org/x200", html, "Model X200 recall affected lot, reason, and corrective action"
    )
    ret_tok = estimate_tokens(opened[0].content)
    red = _reduction_pct(full_tok, ret_tok)
    print(f"[T10] full={full_tok} retrieved={ret_tok} reduction={red:.2f}%")
    for expected in ("Apex Appliances", "2026-08-10", "Lot BW-2316", "Thermal fuse", "Free replacement unit"):
        assert expected in opened[0].content
    assert red >= 70.0
