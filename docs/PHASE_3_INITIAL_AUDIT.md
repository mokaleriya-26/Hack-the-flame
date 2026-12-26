# Phase 3 — Initial Project Audit

Date: 2026-12-26
Project directory: `Hack-the-flame/`

## 1. Existing State (Post-Phase 2 Verification)

- **Pytest suite:** `41 passed, 1 warning` on macOS `arm64` (Python `3.11.14`).
- **Live endpoints verified:**
  - `GET /health` → `HTTP 200`, `agent-search/1`, `status="ok"`.
  - `GET /docs` → `HTTP 200`, Swagger UI present.
  - `GET /openapi.json` → exposes `/health` (`GET`), `/find` (`POST`), `/inspect` (`POST`), `/open` (`POST`).
  - `POST /find`, `POST /inspect`, `POST /open` → validate `agent-search/1` payloads, currently return `HTTP 501` `error.code="unsupported"`.
- **Middleware:** `X-Request-ID`, method, path, status, and duration logged to `flame.http` without logging bodies, `account`, or sensitive headers.
- **Preserved files:** `server.py`, `scripts/setup_*`, `scripts/run_*`, `benchmarks/run-benchmark.sh`, `app/api/routes/inspect.py`, `app/api/routes/open.py`.

## 2. Official `POST /find` Contract Verification (`agent-search/1`)

Source: https://hack.produck.dev/flame/benchmark (verified in Phases 1–2 and `docs/API_CONTRACTS.md`).

- **Request:**
  - `contract`: `"agent-search/1"` (required)
  - `query`: non-blank `string` (required)
  - `role`: `string | null` (optional; free-form role)
  - `freshness`: `null | { max_age_days: int > 0 }` (optional)
  - `source`: `{ search_url: string }` (optional; HTTP/HTTPS URL for benchmark test-site search)
  - `account`: `{ username, password, login_url, cookie }` (optional; **never log or cache**)
- **Success Response (`200 OK`, max 64 KiB UTF-8, no 3xx redirects):**
  - `results`: `0`–`10` items ordered best first.
  - Each item: `url` (HTTP/HTTPS), `title` (`str`), `date` (`YYYY-MM-DD | null`), `trust` (`float 0.0..1.0`), `why` (`str <= 300 chars`).
- **Error Response:**
  - `{ "error": { "code": "unsupported | blocked | not_found | internal", "message": "..." } }`.
- **Timeout:** `20s` per call (`60s` for designated large sources).

## 3. Existing `/find` Modules Inspected

- `app/api/routes/find.py`: thin FastAPI route delegating to `FindService` via `Depends(get_find_service)` — **no changes needed in Phase 3.**
- `app/api/schemas/contract.py`: exact `agent-search/1` models with non-blank `query` validation — **preserve unchanged.**
- `app/core/query_processor.py`: `ProcessedQuery`, `QueryProcessor`, `BasicQueryProcessor` — extend with `SmartQueryProcessor` (keep `BasicQueryProcessor` intact).
- `app/core/search_engine.py`: `CandidateDocument`, `SearchEngine` protocol — extend with optional candidate metadata defaults, `SearchProvider` adapters (`DirectSearchUrlProvider`, optional `BraveSearchProvider`, `TavilySearchProvider`, `ConfigurableJsonSearchProvider`), and `CompositeSearchEngine`.
- `app/core/ranking_engine.py`: `RankedDocument`, `RankingEngine` protocol — add pure-Python Okapi BM25 + combined configurable ranker (`BM25RankingEngine`).
- `app/core/freshness_checker.py`: `FreshnessAssessment`, `FreshnessChecker` protocol — add `DefaultFreshnessChecker` with ISO/HTTP/text date parsing and temporal relevance scoring.
- `app/services/find_service.py`: already orchestrates `query_processor` → `search_engine` → `ranking_engine` → 64 KiB check — wire optional `SQLiteSearchCache` (bypassed when `account` is present) and clean provider-error propagation.

## 4. Known External Unknowns

- Exact query parameter and response shape of benchmark `source.search_url` endpoints are not publicly documented — `DirectSearchUrlProvider` will support both JSON search schemas and HTML search result pages cleanly.
- No live search API keys are configured in `.env` right now; when neither `source.search_url` nor a fallback provider env var is configured, `/find` transparently reports `HTTP 501` `error.code="unsupported"` rather than fabricating results.

## 5. Phase 3 Dependency Decision

- Add **`beautifulsoup4>=4.12.3,<5.0.0`** (pure Python, works identically on Windows and macOS using stdlib `html.parser` — no C build required).
- Implement Okapi BM25, URL normalization, SSRF-safe HTTP fetching (`httpx` + `ipaddress` + `socket`), SQLite caching (`sqlite3`), trust scoring, freshness checking, and spam detection using **stdlib + existing deps** (zero ML/GPU/Redis/Docker dependencies).
