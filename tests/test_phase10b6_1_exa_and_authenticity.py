"""Phase 10B.6.1: Offline tests for Exa secondary search, cost controls, role-query
contamination prevention, generic domain authenticity, and provenance merging.
"""

from __future__ import annotations

import asyncio
import json
import logging
from datetime import date
from pathlib import Path

import httpx
from fastapi.testclient import TestClient

from app.api.dependencies import (
    build_fallback_providers,
    get_find_service,
    has_fallback_search_provider,
)
from app.api.schemas import FindResponse
from app.config import Settings
from app.core.query_processor import SmartQueryProcessor
from app.core.ranking_engine import BM25RankingEngine
from app.core.search_engine import (
    CandidateDocument,
    CompositeSearchEngine,
    ExaSearchProvider,
    TavilySearchProvider,
    deduplicate_candidates,
)
from app.core.trust_scorer import TrustScorer, analyze_source_authenticity
from app.main import create_app
from app.services.find_service import FindService
from app.utils.cache import SQLiteSearchCache
from app.utils.logging import redact_mapping
from app.utils.safe_http import SafeHttpClient

_FIXTURE_PATH = Path(__file__).parent / "fixtures" / "tavily_rfc9110_sanitized.json"


def _mock_http(handler) -> SafeHttpClient:
    return SafeHttpClient(resolve_dns=False, transport=httpx.MockTransport(handler))


def test_exa_maps_camelcase_fields_bounds_snippets_and_sends_x_api_key() -> None:
    captured: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["api_key_header"] = request.headers.get("x-api-key")
        captured["body"] = json.loads(request.content.decode("utf-8"))
        return httpx.Response(
            200,
            json={
                "results": [
                    {
                        "url": "https://docs.python.org/3/library/asyncio.html",
                        "title": "asyncio — Asynchronous I/O",
                        "publishedDate": "2026-10-15T12:00:00.000Z",
                        "author": "Python Software Foundation",
                        "score": 0.91234,
                        "highlights": [
                            "asyncio is a library to write concurrent code.",
                            "Uses the async/await syntax.",
                        ],
                        "text": "X" * 5000,
                    },
                    {
                        "url": "https://example.org/long-summary",
                        "title": "Long Summary",
                        "publishedDate": "2026-06-01",
                        "summary": "S" * 2000,
                    },
                    {
                        "url": "javascript:alert(1)",
                        "title": "Bad JS URL",
                        "highlights": ["Should be skipped"],
                    },
                    "not-a-dict",
                ]
            },
        )

    provider = ExaSearchProvider("test-exa-secret-123", _mock_http(handler), timeout_seconds=5.0)
    results = asyncio.run(provider.search("Python asyncio documentation", limit=5))

    assert captured["url"] == "https://api.exa.ai/search"
    assert captured["api_key_header"] == "test-exa-secret-123"
    assert captured["body"]["numResults"] == 5
    assert captured["body"]["contents"] == {"highlights": {"maxCharacters": 800}}

    assert len(results) == 2
    first = results[0]
    assert first.origin == "exa"
    assert first.published_date == "2026-10-15"
    assert "async/await syntax" in first.snippet
    assert len(first.snippet) <= 1200
    assert first.metadata["providers"] == ["exa"]
    assert first.metadata["author"] == "Python Software Foundation"
    assert first.metadata["provider_score"] == 0.9123

    assert len(results[1].snippet) == 1200


def test_exa_wiring_missing_key_and_malformed_response_safe() -> None:
    http = _mock_http(lambda _r: httpx.Response(200, json={"results": "oops"}))
    s_none = Settings(_env_file=None, search_provider="auto", tavily_api_key=None, exa_api_key=None)
    assert build_fallback_providers(s_none, http) == []
    assert not has_fallback_search_provider(s_none)

    s_both = Settings(_env_file=None, search_provider="auto", tavily_api_key="t-key", exa_api_key="e-key")
    providers = build_fallback_providers(s_both, http)
    assert [p.name for p in providers] == ["tavily", "exa"]
    assert has_fallback_search_provider(s_both)
    assert "t-key" not in repr(s_both) and "e-key" not in repr(s_both)

    s_exa_only = Settings(_env_file=None, search_provider="exa", tavily_api_key="t-key", exa_api_key="e-key")
    assert [p.name for p in build_fallback_providers(s_exa_only, http)] == ["exa"]

    # Malformed response returns [] safely.
    bad_exa = ExaSearchProvider("e-key", http)
    assert asyncio.run(bad_exa.search("query", limit=5)) == []


def test_tavily_first_conditional_exa_and_error_isolation(flame_log_stream) -> None:
    calls: list[str] = []

    class _TavilySufficient:
        name = "tavily"

        async def search(self, query: str, *, limit: int, account=None):
            calls.append(f"tavily:{query}")
            return [
                CandidateDocument(
                    url=f"https://docs.example.org/p{i}",
                    title=f"Official Guide {i}",
                    snippet="Clean authoritative documentation snippet.",
                    origin="tavily",
                )
                for i in range(6)
            ]

    class _ExaSpy:
        name = "exa"

        async def search(self, query: str, *, limit: int, account=None):
            calls.append(f"exa:{query}")
            return [
                CandidateDocument(
                    url="https://exa-only.example.org/doc",
                    title="Exa Doc",
                    snippet="Secondary provider result.",
                    origin="exa",
                )
            ]

    http = _mock_http(lambda _r: httpx.Response(200))
    pq = SmartQueryProcessor().process("FastAPI request validation documentation", role="engineering")

    # 1. Sufficient clean primary pool -> Exa MUST NOT be called AND no role-query contamination!
    eng = CompositeSearchEngine(http_client=http, fallback_providers=[_TavilySufficient(), _ExaSpy()])
    items = asyncio.run(eng.search(pq, limit=10))
    assert len(items) == 6
    assert calls == ["tavily:FastAPI request validation documentation"]
    assert "limits" not in calls[0].lower()

    # 2. Insufficient primary pool -> Exa IS called conditionally and merged.
    calls.clear()

    class _TavilyThin:
        name = "tavily"

        async def search(self, query: str, *, limit: int, account=None):
            calls.append("tavily")
            return [
                CandidateDocument(url="https://docs.example.org/only1", title="One", snippet="Single result.", origin="tavily")
            ]

    eng_thin = CompositeSearchEngine(http_client=http, fallback_providers=[_TavilyThin(), _ExaSpy()])
    items_thin = asyncio.run(eng_thin.search(pq, limit=10))
    assert calls == ["tavily", "exa:FastAPI request validation documentation"]
    assert {c.url for c in items_thin} == {"https://docs.example.org/only1", "https://exa-only.example.org/doc"}

    # 3. Low-quality/mirror-dominated primary pool -> Exa IS called.
    calls.clear()

    class _TavilyMirrors:
        name = "tavily"

        async def search(self, query: str, *, limit: int, account=None):
            calls.append("tavily")
            return [
                CandidateDocument(
                    url=f"https://redtiger-www-rfc--editor-org.fakehost{i}.com/rfc/rfc9110.pdf",
                    title="Lookalike",
                    snippet="Suspicious mirror.",
                    origin="tavily",
                )
                for i in range(6)
            ]

    eng_lowq = CompositeSearchEngine(http_client=http, fallback_providers=[_TavilyMirrors(), _ExaSpy()])
    items_lowq = asyncio.run(eng_lowq.search(pq, limit=10))
    assert calls == ["tavily", "exa:FastAPI request validation documentation"]
    assert any(c.origin == "exa" for c in items_lowq)

    # 4. Exa timeout/failure when primary returns thin results does NOT crash and logs no secret.
    class _ExaFail:
        name = "exa"

        async def search(self, query: str, *, limit: int, account=None):
            raise httpx.ReadTimeout("timed out x-api-key=super-secret-value")

    eng_err = CompositeSearchEngine(http_client=http, fallback_providers=[_TavilyThin(), _ExaFail()])
    items_err = asyncio.run(eng_err.search(pq, limit=10))
    assert len(items_err) == 1
    assert "super-secret-value" not in flame_log_stream.getvalue()

    # 5. Comparison mode calls both and merges provenance.
    calls.clear()
    eng_cmp = CompositeSearchEngine(
        http_client=http,
        fallback_providers=[_TavilySufficient(), _ExaSpy()],
        comparison_mode=True,
    )
    items_cmp = asyncio.run(eng_cmp.search(pq, limit=10))
    assert len(calls) == 2 and calls[1].startswith("exa:")
    assert any(c.origin == "exa" for c in items_cmp)


def test_cache_hit_avoids_primary_and_secondary_calls(tmp_path: Path) -> None:
    calls = {"count": 0}

    class _Primary:
        name = "tavily"

        async def search(self, query: str, *, limit: int, account=None):
            calls["count"] += 1
            return [
                CandidateDocument(
                    url=f"https://docs.example.org/item-{i}",
                    title=f"Item {i}",
                    snippet="Documentation content for query.",
                    origin="tavily",
                )
                for i in range(6)
            ]

    class _Secondary:
        name = "exa"

        async def search(self, query: str, *, limit: int, account=None):
            calls["count"] += 1
            return []

    http = _mock_http(lambda _r: httpx.Response(200))
    engine = CompositeSearchEngine(http_client=http, fallback_providers=[_Primary(), _Secondary()])
    cache = SQLiteSearchCache(tmp_path / "c.db", enabled=True, ttl_seconds=300)
    settings = Settings(_env_file=None, app_env="test", data_dir=tmp_path / "d", log_dir=tmp_path / "l")
    app = create_app(settings)
    app.dependency_overrides[get_find_service] = lambda: FindService(
        query_processor=SmartQueryProcessor(),
        search_engine=engine,
        ranking_engine=BM25RankingEngine(),
        cache=cache,
    )

    with TestClient(app) as client:
        body = {"contract": "agent-search/1", "query": "Item documentation", "role": "engineering", "freshness": None}
        r1 = client.post("/find", json=body)
        r2 = client.post("/find", json=body)
        assert r1.status_code == 200 and r2.status_code == 200
        assert calls["count"] == 1
        parsed = FindResponse.model_validate(r2.json())
        assert len(parsed.results) == 6


def test_deduplicate_candidates_merges_multi_provider_provenance() -> None:
    c1 = CandidateDocument(
        url="https://www.rfc-editor.org/rfc/rfc9110#section-9",
        title="RFC 9110: HTTP Semantics",
        snippet="Short snippet.",
        published_date=None,
        origin="tavily",
    )
    c2 = CandidateDocument(
        url="https://www.rfc-editor.org/rfc/rfc9110",
        title="RFC 9110: HTTP Semantics",
        snippet="Detailed official specification covering HTTP methods, status codes, and caching semantics.",
        published_date="2022-06-01",
        origin="exa",
        metadata={"author": "IETF", "api_key": "should-never-merge"},
    )
    merged = deduplicate_candidates([c1, c2], limit=10)
    assert len(merged) == 1
    assert merged[0].metadata["providers"] == ["tavily", "exa"]
    assert merged[0].metadata["provider_count"] == 2
    assert merged[0].published_date == "2022-06-01"
    assert "Detailed official specification" in merged[0].snippet
    assert merged[0].metadata.get("author") == "IETF"
    assert "api_key" not in merged[0].metadata


def test_generic_authenticity_classification_and_specialist_fairness() -> None:
    assert analyze_source_authenticity("https://datatracker.ietf.org/doc/html/rfc9110.html").kind == "canonical_primary"
    assert analyze_source_authenticity("https://www.rfc-editor.org/rfc/rfc9110").kind == "canonical_primary"
    assert analyze_source_authenticity("https://nvd.nist.gov/vuln/detail/CVE-2024-1234").kind == "canonical_primary"
    assert analyze_source_authenticity("https://www.epa.gov/clean-air-act-overview").kind == "canonical_primary"
    assert analyze_source_authenticity("https://docs.python.org/3/library/json.html").kind == "canonical_primary"

    # Lookalike impersonation (no hardcoded hostnames)
    look1 = analyze_source_authenticity("https://redtiger-www-rfc--editor-org.mybcgam.com/rfc/rfc9110.pdf")
    assert look1.kind == "lookalike_suspicious" and look1.is_suspicious
    look2 = analyze_source_authenticity("https://nist.gov.sketchy-mirror.biz/vuln/detail/CVE-2024-1")
    assert look2.kind == "lookalike_suspicious" and look2.is_suspicious
    look3 = analyze_source_authenticity("https://docs-1229323288-project.clonehost.example/v8/guides/validation")
    assert look3.kind == "lookalike_suspicious" and look3.is_suspicious
    rehost = analyze_source_authenticity("https://library.example.ac.in/archive/rfc/rfc9110_pdf")
    assert rehost.kind == "mirror" and not rehost.is_canonical_official

    # Wrapper / proxy paths & query params
    wrap1 = analyze_source_authenticity("https://readplace.com/view/www.rfc-editor.org/rfc/rfc9110%23section-5.3")
    assert wrap1.kind == "wrapper" and wrap1.is_suspicious
    wrap2 = analyze_source_authenticity("https://reader.example.net/proxy/https://www.epa.gov/clean-air-act")
    assert wrap2.kind == "wrapper" and wrap2.is_suspicious
    wrap3 = analyze_source_authenticity("https://viewer.example.net/open?url=https://nist.gov/spec")
    assert wrap3.kind == "wrapper" and wrap3.is_suspicious

    # Unofficial mirrors
    mir1 = analyze_source_authenticity("https://ietf.lantern.io/rfcs/rfc-9110.html")
    assert mir1.kind == "mirror" and not mir1.is_canonical_official
    mir2 = analyze_source_authenticity("https://rfc.breadtoasting.com/rfc/9110/9")
    assert mir2.kind == "mirror"
    mir3 = analyze_source_authenticity("https://ee.archive.ubuntu.com/ripe/mirrors/rfc/v3test/rfc9110.html")
    assert mir3.kind == "mirror"

    # URL shorteners
    sh = analyze_source_authenticity("https://bit.ly/3xAbCdE")
    assert sh.kind == "shortener" and sh.is_suspicious

    # Small legitimate independent specialist sites stay neutral (zero penalty!)
    spec1 = analyze_source_authenticity("https://hydro-notes.org/papers/pump-604")
    spec2 = analyze_source_authenticity("https://micro-optics-notes.org/lens-dispersion")
    spec3 = analyze_source_authenticity("https://fastapi.tiangolo.com/tutorial/body/")
    for sp in (spec1, spec2, spec3):
        assert sp.kind == "secondary_legit"
        assert not sp.is_suspicious
        assert sp.trust_delta == 0.0

    # TrustScorer penalizes deceptive lookalike & wrapper sharply relative to canonical.
    ts = TrustScorer()
    t_canon = ts.score(url="https://www.rfc-editor.org/rfc/rfc9110", title="RFC 9110: HTTP Semantics", snippet="Standards track specification.")
    t_mir = ts.score(url="https://ietf.lantern.io/rfcs/rfc-9110.html", title="RFC 9110: HTTP Semantics", snippet="Standards track specification.")
    t_wrap = ts.score(url="https://readplace.com/view/www.rfc-editor.org/rfc/rfc9110", title="RFC 9110: HTTP Semantics", snippet="Standards track specification.")
    t_look = ts.score(url="https://redtiger-www-rfc--editor-org.mybcgam.com/rfc/rfc9110.pdf", title="RFC 9110: HTTP Semantics", snippet="Standards track specification.")
    assert t_canon.score > t_mir.score > t_wrap.score > t_look.score


def test_captured_fixture_and_cross_domain_queries_prefer_canonical_sources() -> None:
    data = json.loads(_FIXTURE_PATH.read_text(encoding="utf-8"))
    cands = deduplicate_candidates([CandidateDocument(**c) for c in data["raw_base"]] + [CandidateDocument(**c) for c in data["raw_role"]], limit=30)
    eng = BM25RankingEngine(reference_date=date(2026, 12, 26))
    pq = SmartQueryProcessor().process(data["query"], role=data["role"])
    ranked = eng.rank(pq, cands, limit=10)

    top_url = ranked[0].url
    assert ("rfc-editor.org" in top_url) or ("datatracker.ietf.org" in top_url)
    top5 = [r.url for r in ranked[:5]]
    assert not any("mybcgam.com" in u for u in top5)
    assert not any("readplace.com" in u for u in top5)

    # Cross-domain: FastAPI docs beats generic engineering blog.
    fastapi_cands = [
        CandidateDocument(
            url="https://randomblog.example.com/fastapi-tips",
            title="FastAPI Tips: Limits, Memory, CPU, Runtime",
            snippet="Overview of runtime limits and memory tips when deploying FastAPI apps.",
        ),
        CandidateDocument(
            url="https://fastapi.tiangolo.com/tutorial/body/",
            title="Request Body - FastAPI",
            snippet="Official documentation for FastAPI request validation using Pydantic models.",
        ),
    ]
    ranked_fa = eng.rank(
        SmartQueryProcessor().process("FastAPI request validation documentation", role="engineering"),
        fastapi_cands,
        limit=2,
    )
    assert ranked_fa[0].url == "https://fastapi.tiangolo.com/tutorial/body/"

    # Cross-domain: zero-relevance authority leak capped <= 0.05.
    zero_rel = eng.rank(
        SmartQueryProcessor().process("quantum superconducting qubit coherence"),
        [
            CandidateDocument(
                url="https://www.epa.gov/clean-air-act-overview",
                title="Clean Air Act Overview",
                snippet="Federal air quality emission standards and rulemaking.",
            )
        ],
        limit=1,
    )
    assert zero_rel[0].score <= 0.05

    # Entity/doc-ID preservation check in base query string.
    pq_id = SmartQueryProcessor().process("CVE-2024-5535 OpenSSL SSL_select_next_proto", role="security")
    assert pq_id.search_string(include_role_terms=False) == "CVE-2024-5535 OpenSSL SSL_select_next_proto"


def test_secret_redaction_covers_exa_api_key_and_header(flame_log_stream) -> None:
    redacted = redact_mapping({"exa_api_key": "exa-secret", "x-api-key": "hdr-secret", "safe": "ok"})
    assert redacted["exa_api_key"] == "[REDACTED]"
    assert redacted["x-api-key"] == "[REDACTED]"
    assert redacted["safe"] == "ok"

    logging.getLogger("flame.test").warning("header x-api-key=super-secret-exa-token failed")
    out = flame_log_stream.getvalue()
    assert "super-secret-exa-token" not in out
    assert "[REDACTED]" in out
