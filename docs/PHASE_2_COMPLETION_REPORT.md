# Phase 2 — Completion Report

Date: 2026-12-26
Status: **Phase 2 complete (pending approval for Phase 3)**

## 1. Files Created

- `docs/PHASE_2_INITIAL_AUDIT.md` — full inspection of Phase 1 structure, dependencies, issues, and plan
- `docs/API_CONTRACTS.md` — official `agent-search/1` contract specification and examples
- `docs/PHASE_2_COMPLETION_REPORT.md` — this report
- `app/api/dependencies.py` — FastAPI `Depends()` service providers
- `app/api/schemas/internal.py` — internal DTOs (`SourceMetadata`, `PageOutline`, `ExtractedContent`)
- `app/core/__init__.py`
- `app/core/query_processor.py` (`ProcessedQuery`, `QueryProcessor`, `BasicQueryProcessor`)
- `app/core/search_engine.py` (`CandidateDocument`, `SearchEngine`)
- `app/core/ranking_engine.py` (`RankedDocument`, `RankingEngine`)
- `app/core/webpage_fetcher.py` (`FetchedPage`, `WebpageFetcher`)
- `app/core/browser_manager.py` (`BrowserRenderResult`, `BrowserManager`)
- `app/core/content_extractor.py` (`ExtractedSlice`, `ContentExtractor`)
- `app/core/evidence_verifier.py` (`EvidenceAssessment`, `EvidenceVerifier`)
- `app/core/freshness_checker.py` (`FreshnessAssessment`, `FreshnessChecker`)
- `app/core/security_filter.py` (`SecurityScanResult`, `SecurityFilter`)
- `app/services/__init__.py`
- `app/services/exceptions.py` (`ServiceError`, `NotImplementedServiceError`, `SliceNotFoundError`, `BlockedSourceError`)
- `app/services/find_service.py` (`FindService`)
- `app/services/inspect_service.py` (`InspectService`)
- `app/services/open_service.py` (`OpenService`)
- `tests/test_phase2_api.py` — OpenAPI, validation, malformed JSON, request-ID logging, secret header protection, mocked end-to-end services, `BasicQueryProcessor`, and cache config tests

## 2. Files Modified

- `app/api/schemas/contract.py` — added non-blank validation for `FindRequest.query` and `OpenRequest.slice_id`
- `app/api/schemas/__init__.py` — exported internal DTOs and conceptual aliases (`SearchResult`, `PageSection`, `PageWarning`, `APIError`)
- `app/api/routes/find.py` — thin route handler calling `FindService` via `Depends`
- `app/api/routes/inspect.py` — thin route handler calling `InspectService` via `Depends`
- `app/api/routes/open.py` — thin route handler calling `OpenService` via `Depends`
- `app/config.py` — added `cache_enabled`, `cache_ttl_seconds`, `cache_db_path`, `max_find_results`, `max_outline_slices`
- `.env.example` — added safe defaults for new cache and bound settings
- `app/main.py` — added `X-Request-ID` + duration + status structured logging middleware, `ServiceError` handler, and updated `/health` endpoint status to `phase_2_placeholder`
- `scripts/smoke_test.py` — updated printed status message from Milestone 1 to Phase 2
- `tests/conftest.py` — added `flame_log_stream` fixture to inspect real `flame` logger output
- `tests/test_health.py` — updated expected `/health` placeholder status
- `tests/test_endpoints.py` — switched log secret-leak test from `caplog` to `flame_log_stream` (fixes false-positive pass caused by `propagate=False`)
- `README.md` — updated architecture, stack, env config, Swagger docs, status, and roadmap

**Preserved untouched:** `server.py`, `app/utils/limits.py`, `app/utils/logging.py`, `scripts/setup_mac.sh`, `scripts/run_mac.sh`, `scripts/setup_windows.bat`, `scripts/run_windows.bat`, `benchmarks/run-benchmark.sh`, `benchmarks/README.md`, `requirements.txt`, `pyproject.toml`, `.gitignore`, `.env`.

## 3. API Endpoints Implemented

| Method & Path | Real or Placeholder | Behavior |
| --- | --- | --- |
| `GET /health` | **Real** | Returns status, version, `agent-search/1`, platform, Python version, UTC timestamp, and endpoint states |
| `GET /docs` | **Real** | Swagger UI displaying all endpoints |
| `GET /openapi.json` | **Real** | OpenAPI schema exposing `/health`, `/find`, `/inspect`, `/open` |
| `POST /find` | **Placeholder** | Validates `agent-search/1` payload → `FindService` → HTTP `501` `unsupported` |
| `POST /inspect` | **Placeholder** | Validates `agent-search/1` payload → `InspectService` → HTTP `501` `unsupported` |
| `POST /open` | **Placeholder** | Validates `agent-search/1` payload → `OpenService` → HTTP `501` `unsupported` (`404` `not_found` verified with mocked extractor) |

## 4. Actual Verification Outputs (macOS `arm64`, Python 3.11.14)

### `GET /health`
```json
{
    "status": "ok",
    "app_name": "Hack the Flame Agent Search Engine",
    "version": "0.1.0",
    "contract": "agent-search/1",
    "environment": "development",
    "platform": "Darwin 27.2.0 (arm64)",
    "python_version": "3.11.14",
    "timestamp": "2026-12-26T07:12:30.259585+00:00",
    "endpoints": {
        "/health": "ready",
        "/find": "phase_2_placeholder",
        "/inspect": "phase_2_placeholder",
        "/open": "phase_2_placeholder"
    }
}
```

### `GET /openapi.json` paths
`{'/health': ['get'], '/find': ['post'], '/inspect': ['post'], '/open': ['post']}`

### `POST /find`
```http
HTTP/1.1 501 Not Implemented
x-request-id: 367d6657f1d6
{"error":{"code":"unsupported","message":"/find is not implemented yet (Phase 2 API foundation)."}}
```

### Pytest (`venv/bin/python -m pytest`)
- Result: **`41 passed, 1 warning in 0.15s`**
- Warning: `StarletteDeprecationWarning` from `fastapi/testclient.py` recommending `httpx2` (non-blocking).
- Bug caught & fixed during Phase 2 testing: `caplog` captured zero lines because `flame` logger sets `propagate = False`; added `flame_log_stream` fixture in `tests/conftest.py` so request-logging and credential-redaction tests genuinely assert against emitted log lines.

### Live smoke test (`scripts/smoke_test.py`)
- All 5 checks passed against the running server on `http://127.0.0.1:8000` (with structured `flame.http` logs verified in server stderr).

## 5. Cross-Platform Status

- **macOS (`arm64`):** Fully tested and passing (`./scripts/setup_mac.sh`, `./scripts/run_mac.sh`, `pytest`, live `curl` + `smoke_test.py`).
- **Windows 10/11:** Scripts preserved and reviewed; **NOT executed on a Windows machine yet.**
- **macOS Intel:** Compatible with the pure-Python dependency stack; **NOT executed on an Intel Mac yet.**

## 6. Outstanding Issues & Unresolved Benchmark Questions

1. Exact protocol/parameter shape of benchmark `source.search_url` endpoints is not published on `/flame/benchmark` — inspect on first practice run.
2. Hidden **final** task set contents (potential Blocker 7 tables/PDFs/charts and Blocker 8 caching/speed).
3. Exact leaderboard tie-breaking between `solved` count and `medianTokens`.
4. Project hand-in submission destination URL (marked "pending confirmation").
5. No live search, fetch, slice, auth-flow, freshness, or injection-filter logic exists yet (all intentionally deferred to Phases 3+).

## 7. Phase 3 Recommendations

1. Implement `POST /find` with:
   - `source.search_url` adapter + safe fallback web discovery.
   - Role-conditioned query expansion (`B9-1`, `B9-2`).
   - Lightweight CPU-only BM25 (`rank-bm25`) + authority/trust + spam penalty (`B6-1`) + freshness/date scoring (`H-FV-01`).
   - Local fixture corpus for deterministic offline `/find` tests.
2. Keep `FindService` contract identical so routes remain untouched.
3. Run first local check once `/inspect` and `/open` are wired in Phase 4.
