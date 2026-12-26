# Hack the Flame 2.0 — AI-Agent Search Engine

A single cross-platform Python backend (**Windows 10/11** and **macOS Apple Silicon / Intel**) implementing the official Hack the Flame 2.0 **`agent-search/1`** HTTP contract so AI agents receive compact, ranked, verified evidence instead of full-page dumps.

- **Official event:** https://hack.produck.dev/flame
- **Official benchmark spec:** https://hack.produck.dev/flame/benchmark
- **Leaderboard:** https://bench.hack.produck.dev/board/flame
- **API contract reference:** [docs/API_CONTRACTS.md](docs/API_CONTRACTS.md)
- **Phase 2 audit & report:** [docs/PHASE_2_INITIAL_AUDIT.md](docs/PHASE_2_INITIAL_AUDIT.md) · [docs/PHASE_2_COMPLETION_REPORT.md](docs/PHASE_2_COMPLETION_REPORT.md)

---

## Technology Stack

- **Runtime:** Python 3.11+ (single shared codebase, CPU-only, no Docker, no mandatory LLM key)
- **API:** FastAPI + Uvicorn
- **Validation & config:** Pydantic v2 + Pydantic Settings + `python-dotenv`
- **HTTP & testing:** HTTPX + Pytest

---

## Current Implementation Status (Phase 2 — API Foundation & Core Architecture)

| Component | Status |
| --- | --- |
| Official `agent-search/1` wire schemas + validation | **Real** (implemented & tested) |
| Internal DTOs (`PageOutline`, `ExtractedContent`, `SourceMetadata`) | **Real** (implemented & tested) |
| `GET /health`, `GET /docs`, `GET /openapi.json` | **Real** (implemented & tested) |
| Structured request-ID logging middleware + credential redaction | **Real** (implemented & tested) |
| Consistent `{ "error": { "code", "message" } }` error handling | **Real** (implemented & tested) |
| Thin routes calling injected services (`app/api/dependencies.py`) | **Real** (implemented & tested) |
| `app/core/` module interfaces (9 modules) + `BasicQueryProcessor` | **Interfaces** (`BasicQueryProcessor` real; others protocols for Phase 3+) |
| `POST /find` (`FindService`) | **Placeholder** (returns HTTP `501` `unsupported` until Phase 3) |
| `POST /inspect` (`InspectService`) | **Placeholder** (returns HTTP `501` `unsupported` until Phase 4) |
| `POST /open` (`OpenService`) | **Placeholder** (returns HTTP `501` `unsupported` until Phase 4) |

---

## Project Architecture

```text
Hack-the-flame/
├── app/
│   ├── __init__.py
│   ├── config.py                  # Env-based Pydantic Settings (pathlib, UTF-8)
│   ├── main.py                    # FastAPI factory, request-ID middleware, error handlers, /health
│   ├── api/
│   │   ├── dependencies.py        # FastAPI Depends() service providers
│   │   ├── routes/
│   │   │   ├── find.py            # Thin POST /find route -> FindService
│   │   │   ├── inspect.py         # Thin POST /inspect route -> InspectService
│   │   │   └── open.py            # Thin POST /open route -> OpenService
│   │   └── schemas/
│   │       ├── __init__.py        # Re-exports official models + conceptual aliases
│   │       ├── contract.py        # Official agent-search/1 request/response schemas
│   │       └── internal.py        # SourceMetadata, PageOutline, ExtractedContent DTOs
│   ├── core/
│   │   ├── query_processor.py     # ProcessedQuery, QueryProcessor, BasicQueryProcessor
│   │   ├── search_engine.py       # CandidateDocument, SearchEngine protocol
│   │   ├── ranking_engine.py      # RankedDocument, RankingEngine protocol
│   │   ├── webpage_fetcher.py     # FetchedPage, WebpageFetcher protocol
│   │   ├── browser_manager.py     # BrowserRenderResult, BrowserManager protocol
│   │   ├── content_extractor.py   # ExtractedSlice, ContentExtractor protocol
│   │   ├── evidence_verifier.py   # EvidenceAssessment, EvidenceVerifier protocol
│   │   ├── freshness_checker.py   # FreshnessAssessment, FreshnessChecker protocol
│   │   └── security_filter.py     # SecurityScanResult, SecurityFilter protocol
│   ├── services/
│   │   ├── exceptions.py          # ServiceError, NotImplementedServiceError, SliceNotFoundError
│   │   ├── find_service.py        # FindService orchestration
│   │   ├── inspect_service.py     # InspectService orchestration
│   │   └── open_service.py        # OpenService orchestration
│   └── utils/
│       ├── limits.py              # 64 KiB / 256 KiB UTF-8 byte checks & token estimator
│       └── logging.py             # UTF-8 logging with secret/account redaction
├── benchmarks/
│   ├── README.md
│   └── run-benchmark.sh           # Official Hack the Flame runner (reference copy)
├── data/                          # Local SQLite/cache directory (gitignored)
├── docs/
│   ├── milestone-1-analysis.md
│   ├── PHASE_2_INITIAL_AUDIT.md
│   ├── API_CONTRACTS.md
│   └── PHASE_2_COMPLETION_REPORT.md
├── logs/                          # UTF-8 application logs (gitignored)
├── scripts/
│   ├── setup_windows.bat
│   ├── run_windows.bat
│   ├── setup_mac.sh
│   ├── run_mac.sh
│   └── smoke_test.py
├── tests/
│   ├── conftest.py
│   ├── test_config.py
│   ├── test_contract_schemas.py
│   ├── test_endpoints.py
│   ├── test_health.py
│   └── test_phase2_api.py
├── .env.example
├── .gitignore
├── pyproject.toml
├── requirements.txt
├── server.py
└── README.md
```

---

## Prerequisites

- **Python 3.11+** (Windows 10/11 or macOS Apple Silicon / Intel)
- **Node.js 22+ and Bash** *(only needed when running `benchmarks/run-benchmark.sh`)*

---

## Setup & Run — macOS

```bash
chmod +x scripts/setup_mac.sh scripts/run_mac.sh
./scripts/setup_mac.sh
./scripts/run_mac.sh
```

Direct command:
```bash
.venv/bin/python server.py --host 127.0.0.1 --port 8000
```

---

## Setup & Run — Windows 10/11

```bat
scripts\setup_windows.bat
scripts\run_windows.bat
```

Direct command:
```bat
.venv\Scripts\python.exe server.py --host 127.0.0.1 --port 8000
```

---

## Environment Configuration

Setup copies `.env.example` to `.env` if absent. Safe defaults:

| Variable | Default | Description |
| --- | --- | --- |
| `HOST` | `127.0.0.1` | Bind address |
| `PORT` | `8000` | Port (`8787` when running `benchmarks/run-benchmark.sh`) |
| `LOG_LEVEL` | `INFO` | `DEBUG`, `INFO`, `WARNING`, `ERROR`, `CRITICAL` |
| `DATA_DIR` | `data` | Data directory (resolved via `pathlib`) |
| `LOG_DIR` | `logs` | UTF-8 log directory |
| `REQUEST_TIMEOUT_SECONDS` | `15` | Default outbound HTTP fetch timeout |
| `CACHE_ENABLED` | `true` | Toggle SQLite response cache (Phase 3+) |
| `CACHE_TTL_SECONDS` | `300` | Cache TTL in seconds (Phase 3+) |
| `CACHE_DB_PATH` | `data/cache.db` | SQLite cache path (Phase 3+) |
| `MAX_FIND_RESULTS` | `10` | Max `/find` results (spec cap: `10`) |
| `MAX_OUTLINE_SLICES` | `200` | Max `/inspect` slices (spec cap: `200`) |

All external API keys are optional and commented out in `.env.example`.

---

## API Endpoints & Swagger Docs

- **Health check:** `GET http://127.0.0.1:8000/health`
- **Swagger UI:** `http://127.0.0.1:8000/docs`
- **OpenAPI JSON:** `http://127.0.0.1:8000/openapi.json`
- **Core contract endpoints:** `POST /find`, `POST /inspect`, `POST /open` (see [docs/API_CONTRACTS.md](docs/API_CONTRACTS.md))

Redirects are disabled (`redirect_slashes=False`), matching the official benchmark requirement.

---

## Running Tests & Smoke Check

```bash
# macOS — offline pytest suite
.venv/bin/python -m pytest

# Windows — offline pytest suite
.venv\Scripts\python.exe -m pytest

# Live smoke test (while server is running)
.venv/bin/python scripts/smoke_test.py --base-url http://127.0.0.1:8000
```

---

## Known Limitations

- `/find`, `/inspect`, and `/open` currently return HTTP `501` `unsupported` — no live search, webpage fetching, dynamic JS rendering, PDF/table slicing, or ranking is implemented yet.
- Windows batch scripts have been preserved and reviewed but **have not yet been executed on Windows**.
- Exact shape of benchmark `source.search_url` endpoints is undocumented publicly and must be confirmed on the first practice run.

---

## Upcoming Phases

- **Phase 3:** `POST /find` implementation (`source.search_url` adapter, fallback discovery, role-aware expansion, BM25 + trust/authority + freshness ranking, spam penalty).
- **Phase 4:** `POST /inspect` & `POST /open` implementation (HTTP-first fetch, SQLite cache, auth-wall detection, scoped `account` handling, Playwright fallback, HTML/table/PDF slicing, prompt-injection filtering, `run-benchmark.sh` `MODE=check` pass).
- **Phase 5:** Live practice runs on `https://bench.hack.produck.dev`, error analysis, `medianTokens` optimization, and final run submission.
