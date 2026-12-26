# Phase 2 — Initial Project Audit

Date: 2026-12-26
Project directory: `Hack-the-flame/` (`origin`: `https://github.com/mokaleriya-26/Hack-the-flame.git`)

## 1. Existing Project Structure

```text
Hack-the-flame/
├── app/
│   ├── __init__.py
│   ├── config.py
│   ├── main.py
│   ├── api/
│   │   ├── __init__.py
│   │   ├── routes/
│   │   │   ├── __init__.py
│   │   │   ├── find.py
│   │   │   ├── inspect.py
│   │   │   └── open.py
│   │   └── schemas/
│   │       ├── __init__.py
│   │       └── contract.py
│   └── utils/
│       ├── __init__.py
│       ├── limits.py
│       └── logging.py
├── benchmarks/
│   ├── README.md
│   └── run-benchmark.sh
├── data/
│   └── .gitkeep
├── docs/
│   └── milestone-1-analysis.md
├── logs/
│   ├── .gitkeep
│   └── app.log          (gitignored runtime log)
├── scripts/
│   ├── run_mac.sh
│   ├── run_windows.bat
│   ├── setup_mac.sh
│   ├── setup_windows.bat
│   └── smoke_test.py
├── tests/
│   ├── __init__.py
│   ├── conftest.py
│   ├── test_config.py
│   ├── test_contract_schemas.py
│   ├── test_endpoints.py
│   └── test_health.py
├── .env                 (gitignored local env)
├── .env.example
├── .gitignore
├── pyproject.toml
├── requirements.txt
├── server.py
└── README.md
```

## 2. Completed Phase 1 Functionality

- Cross-platform project scaffolding using `pathlib`, UTF-8, and `.env` configuration (`app/config.py`).
- Official `agent-search/1` Pydantic models (`app/api/schemas/contract.py`) verified against `https://hack.produck.dev/flame/benchmark`.
- FastAPI app factory (`app/main.py`) with `redirect_slashes=False`, custom exception handlers returning `{ "error": { "code", "message" } }`, and working `GET /health`.
- Three POST route shells (`/find`, `/inspect`, `/open`) validating requests and returning HTTP `501` `unsupported`.
- Byte-limit & token estimation utilities (`app/utils/limits.py`).
- UTF-8 logging with sensitive key redaction (`app/utils/logging.py`).
- Universal `server.py` CLI entry point, macOS/Windows setup & run scripts, and `scripts/smoke_test.py`.
- Offline test suite (`16 passed` on macOS).
- Official `benchmarks/run-benchmark.sh` reference runner downloaded.

## 3. Missing Functionality (Targeted for Phase 2 vs. Later Phases)

**In scope for Phase 2:**
- Dedicated service layer (`app/services/`: `exceptions.py`, `find_service.py`, `inspect_service.py`, `open_service.py`) decoupled from routes via FastAPI dependency injection (`app/api/dependencies.py`).
- Shared core interface modules (`app/core/`: `query_processor.py`, `search_engine.py`, `ranking_engine.py`, `webpage_fetcher.py`, `browser_manager.py`, `content_extractor.py`, `evidence_verifier.py`, `freshness_checker.py`, `security_filter.py`).
- Internal DTOs (`PageOutline`, `ExtractedContent`, `SourceMetadata`) and semantic aliases in `app/api/schemas/`.
- Request-ID + duration + status-code structured request-logging middleware (with no body/secret logging).
- Cache settings and endpoint limit settings in `app/config.py` and `.env.example`.
- Stricter whitespace validation for `FindRequest.query` and `OpenRequest.slice_id` (without restricting valid benchmark inputs).
- Official API contract reference (`docs/API_CONTRACTS.md`) and Phase 2 completion report (`docs/PHASE_2_COMPLETION_REPORT.md`).
- Expanded tests covering `/docs`, `/openapi.json`, malformed JSON, unknown `slice_id` (mocked service), request logging/IDs, empty/whitespace query & slice_id, and role handling.

**Deferred to Phases 3+ (do NOT implement prematurely):**
- Live `source.search_url` adapter, web discovery, BM25/hybrid ranking, and role-conditioned ranking.
- HTTP webpage fetching, SQLite response caching, Playwright JS rendering, and auth-wall login flows.
- HTML/PDF/table slicing, evidence quote verification, temporal/amendment precedence, and prompt-injection filtering.

## 4. Installed Dependencies (`.venv`)

- Python `3.11.14` (macOS `arm64`)
- `fastapi==0.168.5`, `starlette==1.11.2`, `uvicorn==0.58.0`
- `pydantic==2.14.4`, `pydantic-core==2.50.5`, `pydantic-settings==2.16.4`, `python-dotenv==1.2.5`
- `httpx==0.29.0`, `httpcore==1.0.9`, `anyio==4.16.0`
- `pytest==8.4.2`

*(No extra dependencies required for Phase 2.)*

## 5. Current API Status

- `GET /health` → HTTP `200`, ready.
- `POST /find` → HTTP `501`, `error.code="unsupported"` (validates request directly in route).
- `POST /inspect` → HTTP `501`, `error.code="unsupported"` (validates request directly in route).
- `POST /open` → HTTP `501`, `error.code="unsupported"` (validates request directly in route).
- `GET /docs`, `GET /openapi.json` → enabled by FastAPI defaults (not yet asserted in tests).
- `GET /` → HTTP `404` (`error.code="not_found"`).

## 6. Issues & Cross-Platform Concerns Identified

1. **Routes are missing a service layer:** `find.py`, `inspect.py`, `open.py` currently construct `ErrorResponse` directly instead of delegating to `app/services/`.
2. **Missing request-correlation middleware:** Logs do not yet record a per-request ID, HTTP method, path, status code, and duration in milliseconds.
3. **Whitespace-only validation:** `FindRequest.query` and `OpenRequest.slice_id` accept whitespace-only strings (`"   "`).
4. **No `app/core/` interfaces or `app/services/`:** Needed so Phases 3+ can plug in real implementations without altering routes.
5. **Cross-platform status:**
   - All existing Python code uses `pathlib`, UTF-8, and env vars — no hardcoded OS paths or shell calls.
   - `scripts/setup_mac.sh` and `scripts/run_mac.sh` were executed and verified on macOS `arm64`.
   - `scripts/setup_windows.bat` and `scripts/run_windows.bat` are syntactically reviewed and preserved, **not yet executed on Windows 10/11**.
   - Minor UX note (non-breaking): `scripts/run_mac.sh` and `server.py` both print the server URL banner; scripts are kept untouched to preserve working Phase 1 behavior.

## 7. Phase 2 Implementation Plan

1. Preserve all Phase 1 files and `app/api/schemas/contract.py` as the authoritative `agent-search/1` wire contract.
2. Add `docs/API_CONTRACTS.md` documenting exact official schemas, validation rules, error codes, warnings, and examples.
3. Tighten whitespace validation on `query` and `slice_id` in `contract.py`, add internal DTOs in `app/api/schemas/internal.py`, and expose clean aliases from `app/api/schemas/__init__.py`.
4. Extend `app/config.py` and `.env.example` with cache settings and endpoint bounds.
5. Add structured request-logging middleware and `ServiceError` exception handling in `app/main.py`.
6. Create clean `app/core/` interfaces (9 modules) and `app/services/` (`exceptions.py`, `find_service.py`, `inspect_service.py`, `open_service.py`).
7. Wire routes through `app/api/dependencies.py` with rich Swagger metadata.
8. Expand pytest suite (including mocked services for success and `not_found` paths), re-run pytest + live smoke test, update `README.md`, and write `docs/PHASE_2_COMPLETION_REPORT.md`.
