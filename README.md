# Hack the Flame 2.0 — AI-Agent Search Engine

A single cross-platform Python backend (**Windows 10/11** and **macOS Apple Silicon / Intel**) implementing the official Hack the Flame 2.0 **`agent-search/1`** HTTP contract so AI agents receive compact, ranked, verified evidence instead of full-page dumps.

- **Official event:** https://hack.produck.dev/flame
- **Official benchmark spec:** https://hack.produck.dev/flame/benchmark
- **Leaderboard:** https://bench.hack.produck.dev/board/flame
- **Docs:** [API Contracts](docs/API_CONTRACTS.md) · [Ranking Methodology](docs/RANKING_METHODOLOGY.md) · [Phase 6 Audit](PHASE_6_AUDIT.md) · [Phase 6 Final Report](docs/PHASE_6_FINAL_COMPLETION_REPORT.md) · [Phase 7 Benchmark Audit](docs/PHASE_7_BENCHMARK_FAILURE_AUDIT.md) · [Phase 7 Release Readiness](docs/PHASE_7_RELEASE_READINESS_REPORT.md)

---

## Current Implementation Status (Phase 6 — Hardened Full Pipeline)

| Component | Status |
| --- | --- |
| `GET /`, `GET /health`, `GET /docs`, `GET /openapi.json` | **Ready** |
| `POST /find` (query processor, fragment stripping, `source.search_url`, Tavily/Brave/generic JSON fallback, balanced role discovery, BM25 + entity-domain + role + trust + freshness + spam, SQLite cache) | **Ready** (needs `source.search_url` or provider key in `.env`) |
| `POST /inspect` (SSRF-safe fetch, CSRF-aware origin-scoped form login, login-wall/JS/pagination/injection detection, bounded pagination following, BM25+IDF+evidence outline ranking, tables/charts/dl/reviews/replies/notices/optional PDF) | **Ready** |
| `POST /open` (exact slice retrieval, cache-first consistency, 256 KiB cap, evidence/freshness/security checks) | **Ready** |

---

## Search Engine Architecture (`POST /find`)

```text
POST /find
  -> Pydantic validation (agent-search/1)
  -> SmartQueryProcessor (phrases, entities, dates, role-aware expansion)
  -> SQLiteSearchCache lookup (skipped when `account` is present)
  -> CompositeSearchEngine:
       1. DirectSearchUrlProvider (`source.search_url`, JSON or HTML)
       2. Optional fallback: ConfigurableJsonSearchProvider / Brave / Tavily
     (via SafeHttpClient: SSRF guard, redirect revalidation, byte & timeout caps)
  -> URL normalization & duplicate removal
  -> BM25RankingEngine:
       BM25 + Role relevance + TrustScorer + DefaultFreshnessChecker + Quality - SpamDetector
  -> Honest snippet-based `why` explanation (<= 300 chars), max 10 results, max 64 KiB
```

---

## Technology Stack

- Python 3.11+ (CPU-only, no Docker, no Redis, no GPU, no mandatory LLM key)
- FastAPI, Uvicorn, Pydantic v2, Pydantic Settings, `python-dotenv`
- HTTPX, `certifi`, BeautifulSoup4 (`html.parser`), stdlib `sqlite3`
- Optional extras: `pymupdf` (PDFs), `lxml` (faster HTML parsing), `playwright` (JS-only SPAs)
- Pytest (offline deterministic unit, integration, and Phase 6 regression tests)

---

## Setup & Run

**macOS:**
```bash
./scripts/setup_mac.sh
./scripts/run_mac.sh
```

**Windows 10/11:**
```bat
scripts\setup_windows.bat
scripts\run_windows.bat
```

Default URL: `http://127.0.0.1:8000` · Health: `/health` · Swagger: `/docs` · OpenAPI: `/openapi.json`.

---

## Search Provider & Ranking Configuration (`.env`)

No API key is required to start the server or handle requests supplying `source.search_url`. To enable fallback web discovery, set **one or more** of:

| Variable | Default | Purpose |
| --- | --- | --- |
| `SEARCH_PROVIDER` | `auto` | `auto`, `none`, `generic_json`, `brave`, or `tavily` |
| `SEARCH_PROVIDER_URL` | *(unset)* | Generic JSON search endpoint (e.g., SearXNG `?format=json`) |
| `SEARCH_PROVIDER_QUERY_PARAM` | `q` | Query parameter name for `source.search_url` / generic JSON |
| `BRAVE_SEARCH_API_KEY` | *(unset)* | Enables Brave Search API fallback |
| `TAVILY_API_KEY` | *(unset)* | Enables Tavily Search API fallback |
| `ALLOW_PRIVATE_NETWORK_URLS` | `false` | Keep `false` in production (SSRF protection) |
| `SEARCH_TIMEOUT_SECONDS` | `10` | Per-provider HTTP timeout |
| `MAX_SEARCH_CANDIDATES` | `30` | Candidate cap before ranking |
| `MAX_FETCH_BYTES` | `2097152` | Max HTTP response bytes (2 MiB) |
| `CACHE_ENABLED` / `CACHE_TTL_SECONDS` | `true` / `300` | SQLite TTL cache |
| `RANK_WEIGHT_*` | see `.env.example` | Configurable ranking weights (see [RANKING_METHODOLOGY.md](docs/RANKING_METHODOLOGY.md)) |

---

## Example API Requests

### `POST /find`
```bash
curl -X POST http://127.0.0.1:8000/find \
  -H "Content-Type: application/json" \
  -d '{
    "contract": "agent-search/1",
    "query": "Cloudflare Workers paid plan",
    "role": "security",
    "freshness": { "max_age_days": 365 },
    "source": { "search_url": "https://your-search-endpoint.example/search" }
  }'
```

### `POST /inspect`
```bash
curl -X POST http://127.0.0.1:8000/inspect \
  -H "Content-Type: application/json" \
  -d '{
    "contract": "agent-search/1",
    "url": "https://example.com",
    "query": "example domain"
  }'
```

### `POST /open`
```bash
curl -X POST http://127.0.0.1:8000/open \
  -H "Content-Type: application/json" \
  -d '{
    "contract": "agent-search/1",
    "url": "https://example.com",
    "slice_id": "overview"
  }'
```

When neither `source.search_url` nor a fallback provider is configured, `/find` honestly returns:
```json
{
  "error": {
    "code": "unsupported",
    "message": "No search provider is configured. Supply `source.search_url` in the request or configure SEARCH_PROVIDER_URL, BRAVE_SEARCH_API_KEY, or TAVILY_API_KEY."
  }
}
```

---

## Optional Dependencies & Database Location

- **SQLite cache & version history:** Stored locally at `data/cache.db` (override via `CACHE_DB_PATH`). Holds `search_cache`, `page_cache`, `slice_cache`, and `page_versions` (public non-authenticated pages only; WAL sidecars ignored by Git).
- **Optional PDF extraction (PyMuPDF):**
  - macOS: `.venv/bin/python -m pip install pymupdf`
  - Windows: `.venv\Scripts\python.exe -m pip install pymupdf`
- **Optional JS rendering fallback (Playwright):**
  - macOS: `.venv/bin/python -m pip install playwright && .venv/bin/python -m playwright install chromium`
  - Windows: `.venv\Scripts\python.exe -m pip install playwright && .venv\Scripts\python.exe -m playwright install chromium`
  - Enable in `.env`: `PLAYWRIGHT_ENABLED=true`

---

## Running Tests & Smoke Check

```bash
# macOS
.venv/bin/python -m compileall -q app tests scripts server.py
.venv/bin/python -m pytest
.venv/bin/python scripts/smoke_test.py --base-url http://127.0.0.1:8000

# Windows
.venv\Scripts\python.exe -m compileall -q app tests scripts server.py
.venv\Scripts\python.exe -m pytest
.venv\Scripts\python.exe scripts\smoke_test.py --base-url http://127.0.0.1:8000
```

---

## Troubleshooting

- **Port already in use (`Errno 48` / `10048`):** Override with `PORT=8787 ./scripts/run_mac.sh` (macOS) or `set PORT=8787 && scripts\run_windows.bat` (Windows).
- **`/find` returns HTTP `501`:** Expected when neither `source.search_url` nor a fallback provider (`TAVILY_API_KEY`, `BRAVE_SEARCH_API_KEY`, `SEARCH_PROVIDER_URL`) is configured in `.env`.
- **SSL certificate errors on macOS:** Core dependencies include `certifi`, which `SafeHttpClient` loads automatically. Re-run `./scripts/setup_mac.sh` if `.venv` is outdated.
- **SQLite lock errors:** Ensure only one server instance writes to `data/cache.db`, or temporarily set `CACHE_ENABLED=false`.

---

## Known Limitations

- Live web search without `source.search_url` requires a configured fallback provider in `.env` (`SEARCH_PROVIDER_URL`, `BRAVE_SEARCH_API_KEY`, or `TAVILY_API_KEY`).
- Optional JS rendering (`PLAYWRIGHT_ENABLED=true`) and PDF extraction require installing `playwright` / `pymupdf` separately and are not installed in the default macOS `.venv`.
- Multi-page pagination is intentionally capped (`MAX_PAGINATION_PAGES=5`) and strictly restricted to the same origin.
- See [docs/PHASE_6_FINAL_COMPLETION_REPORT.md](docs/PHASE_6_FINAL_COMPLETION_REPORT.md) and [docs/PHASE_7_RELEASE_READINESS_REPORT.md](docs/PHASE_7_RELEASE_READINESS_REPORT.md) for current macOS / Windows verification status.
