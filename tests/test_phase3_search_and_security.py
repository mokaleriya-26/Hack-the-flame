"""Offline tests for URL utils, SSRF safety, search providers, caching, and /find API."""

from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from app.api.dependencies import get_find_service
from app.api.schemas import AccountCredentials, FindResponse, SourceHint
from app.config import Settings
from app.core.query_processor import SmartQueryProcessor
from app.core.ranking_engine import BM25RankingEngine
from app.core.search_engine import (
    BraveSearchProvider,
    CandidateDocument,
    CompositeSearchEngine,
    ConfigurableJsonSearchProvider,
    DirectSearchUrlProvider,
    deduplicate_candidates,
)
from app.main import create_app
from app.services.exceptions import ServiceError
from app.services.find_service import FindService
from app.utils.cache import SQLiteSearchCache, build_find_cache_key
from app.utils.safe_http import (
    ResponseTooLargeError,
    SafeHttpClient,
    UnsafeURLError,
    validate_public_url,
)
from app.utils.url_utils import normalize_url


def test_url_normalization_and_deduplication() -> None:
    u1 = "https://www.Example.org/ferry/?utm_source=x&page=2&fbclid=abc"
    u2 = "https://example.org/ferry?page=2"
    assert normalize_url(u1) == normalize_url(u2)

    deduped = deduplicate_candidates(
        [
            CandidateDocument(url=u1, title="Ferry", snippet="Weekend departures 09:00 and 14:00."),
            CandidateDocument(url=u2, title="Ferry", snippet="Weekend departures 09:00 and 14:00."),
            CandidateDocument(url="https://mirror.example.org/copy", title="Ferry", snippet="Weekend departures 09:00 and 14:00."),
            CandidateDocument(url="ftp://example.org/bad", title="Bad", snippet="Invalid scheme."),
        ],
        limit=10,
    )
    assert len(deduped) == 1
    assert deduped[0].domain == "example.org"


@pytest.mark.parametrize(
    "bad_url",
    [
        "http://localhost:8000/secret",
        "http://127.0.0.1/admin",
        "http://10.0.0.5/internal",
        "http://192.168.1.1/router",
        "http://172.16.0.10/status",
        "http://169.254.169.254/latest/meta-data/",
        "http://metadata.google.internal/computeMetadata/v1/",
        "http://[::1]/loopback",
        "file:///etc/passwd",
        "ftp://example.org/data",
    ],
)
def test_validate_public_url_blocks_unsafe_targets(bad_url: str) -> None:
    with pytest.raises(UnsafeURLError):
        validate_public_url(bad_url, resolve_dns=False)


def test_safe_http_blocks_redirect_to_private_ip_and_oversized_response() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if "redir.example.org" in str(request.url):
            return httpx.Response(302, headers={"Location": "http://127.0.0.1:9000/internal"})
        if "huge.example.org" in str(request.url):
            return httpx.Response(200, content=b"x" * 2048, headers={"Content-Type": "text/plain"})
        return httpx.Response(200, text="ok")

    client = SafeHttpClient(
        max_bytes=1024,
        resolve_dns=False,
        transport=httpx.MockTransport(handler),
    )

    with pytest.raises(UnsafeURLError):
        asyncio.run(client.get("https://redir.example.org/start"))

    with pytest.raises(ResponseTooLargeError):
        asyncio.run(client.get("https://huge.example.org/blob"))


def test_safe_http_scopes_cookie_only_to_allowed_origin() -> None:
    seen_cookies: dict[str, str | None] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen_cookies[str(request.url.host)] = request.headers.get("cookie")
        return httpx.Response(200, json={"results": []})

    client = SafeHttpClient(resolve_dns=False, transport=httpx.MockTransport(handler))

    async def _run() -> None:
        await client.get(
            "https://site-a.example.org/search",
            cookie="sid=secret",
            cookie_allowed_origin="https://site-a.example.org/login",
        )
        await client.get(
            "https://other.example.org/search",
            cookie="sid=secret",
            cookie_allowed_origin="https://site-a.example.org/login",
        )

    asyncio.run(_run())
    assert seen_cookies["site-a.example.org"] == "sid=secret"
    assert seen_cookies["other.example.org"] is None


def test_direct_search_url_parses_json_and_html_and_handles_errors() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        host = request.url.host
        if host == "json.example.org":
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "url": "https://json.example.org/doc/1",
                            "title": "Official Spec",
                            "snippet": "Primary specification released in 2026.",
                            "date": "2026-11-01",
                        },
                        {"url": "javascript:alert(1)", "title": "Bad"},
                    ]
                },
            )
        if host == "html.example.org":
            return httpx.Response(
                200,
                content=b"""
                <html><body><main>
                  <article class="result">
                    <h2><a href="/thread/42">Pump Fix Guide</a></h2>
                    <time datetime="2026-10-05">Oct 5, 2026</time>
                    <p>Replace the thermal overload relay when the pump trips after 20 minutes.</p>
                  </article>
                </main></body></html>
                """,
                headers={"Content-Type": "text/html; charset=utf-8"},
            )
        if host == "broken.example.org":
            return httpx.Response(200, text="{bad json", headers={"Content-Type": "application/json"})
        raise httpx.ReadTimeout("timed out")

    http = SafeHttpClient(resolve_dns=False, transport=httpx.MockTransport(handler))

    json_items = asyncio.run(DirectSearchUrlProvider("https://json.example.org/search", http).search("spec", limit=10))
    assert len(json_items) == 1
    assert json_items[0].published_date == "2026-11-01"

    html_items = asyncio.run(DirectSearchUrlProvider("https://html.example.org/search", http).search("pump", limit=10))
    assert len(html_items) == 1
    assert html_items[0].url == "https://html.example.org/thread/42"
    assert html_items[0].published_date == "2026-10-05"

    with pytest.raises(RuntimeError):
        asyncio.run(DirectSearchUrlProvider("https://broken.example.org/search", http).search("q", limit=10))


def test_composite_search_engine_fallback_missing_and_all_failed() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "primary.example.org":
            return httpx.Response(500, text="error")
        if request.url.host == "timeout.example.org":
            raise httpx.ReadTimeout("boom")
        if request.url.host == "empty.example.org":
            return httpx.Response(200, json={"results": []})
        if request.url.host == "api.search.brave.com":
            return httpx.Response(
                200,
                json={
                    "web": {
                        "results": [
                            {
                                "url": "https://developers.example.com/limits",
                                "title": "Runtime Limits",
                                "description": "CPU time and memory limits for workers.",
                                "age": "2026-11-12",
                            }
                        ]
                    }
                },
            )
        return httpx.Response(200, json={"results": []})

    http = SafeHttpClient(resolve_dns=False, transport=httpx.MockTransport(handler))
    proc = SmartQueryProcessor()
    pq = proc.process("workers limits", role="engineering")

    # 1. No source and no fallback -> transparent 501 unsupported (no fake results)
    empty_engine = CompositeSearchEngine(http_client=http, fallback_providers=[])
    with pytest.raises(ServiceError) as exc_info:
        asyncio.run(empty_engine.search(pq))
    assert exc_info.value.status_code == 501
    assert exc_info.value.code == "unsupported"

    # 2. P0.1: Explicit `source.search_url` stays strictly isolated — failure MUST NOT leak to public Brave.
    fallback_engine = CompositeSearchEngine(
        http_client=http,
        fallback_providers=[BraveSearchProvider("fake-key", http)],
    )
    with pytest.raises(ServiceError) as iso_exc:
        asyncio.run(
            fallback_engine.search(pq, source=SourceHint(search_url="https://primary.example.org/search"))
        )
    assert iso_exc.value.status_code == 502
    assert iso_exc.value.code == "internal"

    # 2b. Without `source.search_url`, public Brave fallback still works normally.
    public_items = asyncio.run(fallback_engine.search(pq))
    assert len(public_items) == 1
    assert public_items[0].origin == "brave"

    # 3. Primary times out and no fallback -> transparent 502 internal error
    with pytest.raises(ServiceError) as timeout_exc:
        asyncio.run(empty_engine.search(pq, source=SourceHint(search_url="https://timeout.example.org/search")))
    assert timeout_exc.value.status_code == 502
    assert timeout_exc.value.code == "internal"

    # 4. Legitimate empty result returns []
    results = asyncio.run(empty_engine.search(pq, source=SourceHint(search_url="https://empty.example.org/search")))
    assert results == []


def test_sqlite_cache_isolates_roles_and_expires(tmp_path: Path) -> None:
    cache = SQLiteSearchCache(tmp_path / "cache.db", enabled=True, ttl_seconds=60)
    k_fin = build_find_cache_key(
        normalized_query="workers plan", role="finance", max_age_days=30, source_search_url=None, provider_signature="mock"
    )
    k_sec = build_find_cache_key(
        normalized_query="workers plan", role="security", max_age_days=30, source_search_url=None, provider_signature="mock"
    )
    assert k_fin != k_sec

    cache.set(k_fin, {"results": [{"url": "https://a.example.com", "title": "Pricing", "date": None, "trust": 0.8, "why": "cost"}]})
    assert cache.get(k_fin) is not None
    assert cache.get(k_sec) is None

    short_cache = SQLiteSearchCache(tmp_path / "short.db", enabled=True, ttl_seconds=1)
    short_cache.set("k", {"results": []})
    assert short_cache.get("k") == {"results": []}
    time.sleep(1.05)
    assert short_cache.get("k") is None

    # Corrupt/unwritable path degrades gracefully without raising.
    bad_cache = SQLiteSearchCache(tmp_path / "nonexistent_dir" / "\x00bad.db", enabled=True, ttl_seconds=60)
    bad_cache.set("k", {"results": []})
    assert bad_cache.get("k") is None


def test_end_to_end_find_api_with_mocked_transport_and_cache(tmp_path: Path) -> None:
    call_count = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal call_count
        call_count += 1
        return httpx.Response(
            200,
            text=json.dumps(
                {
                    "results": [
                        {
                            "url": "https://docs.example.com/workers/pricing",
                            "title": "Workers Paid Plan Pricing",
                            "snippet": "Monthly minimum charge and additional request pricing terms.",
                            "date": "2026-12-01",
                        },
                        {
                            "url": "https://docs.example.com/workers/security",
                            "title": "Workers Tenant Isolation Security",
                            "snippet": "V8 isolate sandbox and vulnerability patch remediation.",
                            "date": "2026-12-01",
                        },
                    ]
                }
            ),
            headers={"Content-Type": "application/json"},
        )

    settings = Settings(app_env="test", data_dir=tmp_path / "d", log_dir=tmp_path / "l")
    http = SafeHttpClient(resolve_dns=False, transport=httpx.MockTransport(handler))
    engine = CompositeSearchEngine(
        http_client=http,
        fallback_providers=[ConfigurableJsonSearchProvider("https://search.example.org/api", http)],
    )
    cache = SQLiteSearchCache(tmp_path / "find_cache.db", enabled=True, ttl_seconds=300)
    app = create_app(settings)
    app.dependency_overrides[get_find_service] = lambda: FindService(
        query_processor=SmartQueryProcessor(),
        search_engine=engine,
        ranking_engine=BM25RankingEngine(),
        cache=cache,
    )

    with TestClient(app) as client:
        # Finance query
        r1 = client.post(
            "/find",
            json={"contract": "agent-search/1", "query": "Workers paid plan", "role": "finance", "freshness": None},
        )
        assert r1.status_code == 200
        parsed1 = FindResponse.model_validate(r1.json())
        assert parsed1.results[0].url == "https://docs.example.com/workers/pricing"
        count_after_first = call_count

        # Repeat finance query hits SQLite cache (no extra network call)
        r1_cached = client.post(
            "/find",
            json={"contract": "agent-search/1", "query": "Workers paid plan", "role": "finance", "freshness": None},
        )
        assert r1_cached.status_code == 200
        assert call_count == count_after_first

        # Security query MUST miss finance cache entry and rank security doc first
        r2 = client.post(
            "/find",
            json={"contract": "agent-search/1", "query": "Workers paid plan", "role": "security", "freshness": None},
        )
        assert r2.status_code == 200
        parsed2 = FindResponse.model_validate(r2.json())
        assert parsed2.results[0].url == "https://docs.example.com/workers/security"
        assert call_count > count_after_first

        # Authenticated request bypasses cache
        count_before_auth = call_count
        r3 = client.post(
            "/find",
            json={
                "contract": "agent-search/1",
                "query": "Workers paid plan",
                "role": "finance",
                "freshness": None,
                "account": AccountCredentials(
                    username="u",
                    password="p",
                    login_url="https://site.example.org/login",
                    cookie="sid=abc",
                ).model_dump(),
            },
        )
        assert r3.status_code == 200
        assert call_count > count_before_auth

        # /inspect and /open reject unsafe private URLs with official blocked error envelope.
        assert client.post("/inspect", json={"contract": "agent-search/1", "url": "http://127.0.0.1/secret", "query": "q"}).status_code == 403
        assert client.post("/open", json={"contract": "agent-search/1", "url": "http://127.0.0.1/secret", "slice_id": "s1"}).status_code == 403
