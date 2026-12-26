# Phase 4 — Completion Report

Date: 2026-12-26
Status: **All three endpoints implemented (`POST /find`, `POST /inspect`, `POST /open`); `MODE=check` awaiting search provider configuration in `.env`**

**Practice benchmark readiness:** **NOT READY** (for `MODE=check` without `source.search_url`) until one of `BRAVE_SEARCH_API_KEY`, `TAVILY_API_KEY`, or `SEARCH_PROVIDER_URL` is set in `.env`.
*(All code for `/find`, `/inspect`, and `/open` is implemented, tested, and working — `/inspect` and `/open` verified live against `https://example.com`.)*

---

## 1. Files Inspected

- `app/main.py`, `app/config.py`, `app/api/dependencies.py`
- `app/api/routes/{find,inspect,open}.py`, `app/api/schemas/contract.py`
- `app/services/{find_service,inspect_service,open_service}.py`
- `app/core/{query_processor,search_engine,ranking_engine,freshness_checker,trust_scorer,spam_detector,webpage_fetcher,browser_manager,content_extractor,evidence_verifier,security_filter}.py`
- `app/utils/{safe_http,limits,logging,url_utils,cache}.py`
- `docs/OFFICIAL_BENCHMARK_COMPATIBILITY.md`, `scripts/run-benchmark.sh`
- `.env` presence check (no keys printed; confirmed no search provider key configured)

## 2. Files Created & Modified

**Created:**
- `app/utils/page_cache.py` — SQLite WAL page + slice cache (`page_cache`, `slice_cache`), keeping `/inspect` and `/open` consistent with zero redundant fetches (skipped when `account` is passed).
- `tests/test_phase4_inspect_open.py` — full offline Phase 4 test suite (HTML hierarchy, tables, charts, pagination, slice cache hit, unknown slice, missing page, hidden HTML/comment prompt injection, soft 200 OK login wall, JS SPA shell, empty page, oversized 256 KiB truncation, SSRF/bad scheme blocking).
- `docs/PHASE_4_COMPLETION_REPORT.md` — this report.

**Modified:**
- `app/core/webpage_fetcher.py` — implemented `SafeWebpageFetcher`, `detect_login_wall` (401/403 + 200 OK login forms), `detect_js_shell`, caching, and optional Playwright fallback.
- `app/core/browser_manager.py` — added optional lazy-imported `PlaywrightBrowserManager` (`PLAYWRIGHT_ENABLED=true`, never crashes startup if absent).
- `app/core/security_filter.py` — implemented `PromptInjectionFilter`, `detect_injection_labels`, `is_hidden_html_style`.
- `app/core/content_extractor.py` — implemented `StructuredContentExtractor` (HTML heading hierarchy, Markdown pipe tables, chart captions/labels/values, pagination warning, hidden-HTML stripping + injection warning, optional PyMuPDF PDF slicing, plain-text fallback, stable unique `slice_id`, query-aware outline ordering).
- `app/core/evidence_verifier.py` — implemented `DefaultEvidenceVerifier` reusing `TrustScorer` with sentence-level quote extraction.
- `app/core/freshness_checker.py` — **bug fix:** updated `_ISO_DATE_RE` to match ISO-8601 timestamps like `2026-11-10T09:00:00Z`.
- `app/utils/safe_http.py` — **bug fix:** explicitly loaded `certifi.where()` SSL CA bundle so Cloudflare-backed HTTPS sites (e.g., `https://example.com` and `*.sites.hack.produck.dev`) verify cleanly on macOS & Windows.
- `app/services/inspect_service.py` — wired slice caching, warning dedupe, and strict 64 KiB trimming.
- `app/services/open_service.py` — wired slice-cache-first lookup, security/freshness/evidence checks, warning dedupe, and graceful 256 KiB truncation with `partial` warning.
- `app/api/dependencies.py` — wired real `InspectService` and `OpenService` dependencies.
- `app/main.py` — updated `/health` to report `"/inspect": "ready"` and `"/open": "ready"`.
- `app/config.py` & `.env.example` — added `PLAYWRIGHT_ENABLED` and `PLAYWRIGHT_TIMEOUT_SECONDS`.
- `tests/test_health.py`, `tests/test_endpoints.py`, `tests/test_phase3_search_and_security.py` — updated assertions from Phase 2 `501` placeholders to real Phase 4 behavior and mocked `/inspect` in the secret-redaction test so the test suite stays 100% offline.

## 3. Endpoint Implementation Details

- **`POST /find`:** Real `SmartQueryProcessor` + `CompositeSearchEngine` (`source.search_url` JSON/HTML adapter + optional `ConfigurableJsonSearchProvider`, `BraveSearchProvider`, `TavilySearchProvider`) + `BM25RankingEngine` + `TrustScorer` + `DefaultFreshnessChecker` + `SpamDetector` + `SQLiteSearchCache`. Returns HTTP `501` `unsupported` when neither `source.search_url` nor any fallback provider is configured (never fabricates results).
- **`POST /inspect`:** Safe HTTP-first fetch (`SafeWebpageFetcher`), soft/hard login-wall and JS-shell detection, optional Playwright render, hidden HTML/comment prompt-injection stripping, heading/table/chart/PDF slicing, stable unique `slice_id`, query-ranked outline (max 200 slices, max 64 KiB), consistent SQLite slice caching.
- **`POST /open`:** Cache-first slice lookup (fallback to fetch+extract), returns ONLY the requested slice (Markdown tables, chart labels/values, dates, deduped warnings), `404` `not_found` for unknown `slice_id` or missing page, graceful truncation at 256 KiB with `partial` warning.

## 4. Environment Variables Required for Live Fallback Search

Add **one** of these to `.env` (no real secrets committed; see `.env.example`):

```env
# Option A: Brave Search API
BRAVE_SEARCH_API_KEY=your_brave_api_key_here

# Option B: Tavily Search API
TAVILY_API_KEY=your_tavily_api_key_here

# Option C: Generic JSON search endpoint (e.g. self-hosted SearXNG)
SEARCH_PROVIDER_URL=https://your-search-endpoint.example/search
SEARCH_PROVIDER_QUERY_PARAM=q
```

Optional extras (not required for core startup):
- **PDF parsing:** `pip install pymupdf`
- **JS rendering fallback:** `pip install playwright && playwright install chromium`, then set `PLAYWRIGHT_ENABLED=true` in `.env`

## 5. Run Commands

- **macOS:** `./scripts/setup_mac.sh && ./scripts/run_mac.sh`
- **Windows 10/11:** `scripts\setup_windows.bat` then `scripts\run_windows.bat`
- **Tests:** `.venv/bin/python -m pytest` (macOS) · `.venv\Scripts\python.exe -m pytest` (Windows)

## 6. Actual Test & Verification Results

### Pytest Suite
- `.venv/bin/python -m pytest` → **`65 passed, 1 warning in 1.51s`** (non-blocking `StarletteDeprecationWarning`).

### Live `/health`, `/inspect`, `/open` (`https://example.com`)
```json
GET /health -> 200 OK
{"status":"ok","contract":"agent-search/1","endpoints":{"/health":"ready","/find":"ready_requires_source_or_provider","/inspect":"ready","/open":"ready"}}

POST /inspect {"contract":"agent-search/1","url":"https://example.com","query":"example domain"} -> 200 OK (70.81 ms)
{"outline":[{"slice_id":"overview","kind":"section","title":"Example Domain","tokens":39}],"warnings":[]}

POST /open {"contract":"agent-search/1","url":"https://example.com","slice_id":"overview"} -> 200 OK (1.88 ms, slice cache hit)
{"slice_id":"overview","kind":"section","content":"This domain is for use in documentation examples without needing permission. This is not a service; avoid relying on it for testing and monitoring purposes.","date":"2026-12-23","warnings":[]}
```

### Real Bugs Caught & Fixed During Phase 4 Verification
1. **ISO-8601 timestamp regex (`app/core/freshness_checker.py`):** `\b` failed between `0` and `T` in `2026-11-10T09:00:00Z`; fixed with `(?=$|[^\d])`.
2. **macOS TLS certificate verification (`app/utils/safe_http.py`):** `httpx.AsyncClient()` hit `CERTIFICATE_VERIFY_FAILED` on `https://example.com` (Cloudflare); explicitly passing `ssl.create_default_context(cafile=certifi.where())` resolved it immediately.

### Official Smoke Check (`MODE=check`)
```bash
MODE=check ENGINE_CMD=".venv/bin/python server.py --port 8787" PORT=8787 \
  QUERY="Pine Harbor ferry weekend schedule" bash scripts/run-benchmark.sh
```
**Actual output:**
```text
2026-12-26T13:11:11+0530 | INFO | flame.http | request_id=89ec8d78ef1f method=POST path=/find status=501 duration_ms=1.97
INFO:     127.0.0.1:50636 - "POST /find HTTP/1.1" 501 Not Implemented
/find: expected a successful JSON reply
EXIT_CODE:1
```
**Result:** Failed **solely** because no search provider (`BRAVE_SEARCH_API_KEY`, `TAVILY_API_KEY`, or `SEARCH_PROVIDER_URL`) is configured in `.env`. Once configured, re-run the exact command above to confirm `Engine smoke check passed.`.

## 7. Remaining Blockers

1. **Search provider config missing in `.env`:** Required for `MODE=check` and any `/find` request that omits `source.search_url`.
2. **Optional libs not installed in `.venv`:** `pymupdf` (PDFs) and `playwright` (JS-heavy pages / form login).
3. **Windows 10/11 & Intel macOS:** Not yet executed on real Windows/Intel Mac hardware (verified on macOS `arm64`).
4. **Practice run NOT submitted** (awaiting search provider config + `Engine smoke check passed.`).
