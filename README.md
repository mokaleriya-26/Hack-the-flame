# Hack the Flame 2.0 — AI-Agent Search Engine

A single cross-platform Python backend (**Windows 10/11** and **macOS Apple Silicon / Intel**) implementing the official Hack the Flame 2.0 **`agent-search/1`** HTTP contract so AI agents receive compact, ranked, verified evidence instead of full-page dumps.

- **Official event:** https://hack.produck.dev/flame
- **Official benchmark spec:** https://hack.produck.dev/flame/benchmark
- **Leaderboard:** https://bench.hack.produck.dev/board/flame
- **Docs:** [API Contracts](docs/API_CONTRACTS.md) · [Ranking Methodology](docs/RANKING_METHODOLOGY.md) · [Phase 3 Audit](docs/PHASE_3_INITIAL_AUDIT.md) · [Phase 3 Benchmark Results](docs/PHASE_3_BENCHMARK_RESULTS.md) · [Phase 3 Report](docs/PHASE_3_COMPLETION_REPORT.md)

---

## Current Implementation Status (Phase 3 — Real `/find` Search Engine)

| Component | Status |
| --- | --- |
| `GET /health`, `GET /docs`, `GET /openapi.json` | **Real** |
| `POST /find` query processor & role-aware expansion (`SmartQueryProcessor`) | **Real** |
| `source.search_url` adapter (JSON & HTML) + optional fallback providers | **Real** (needs `source.search_url` or provider env var) |
| URL normalization, tracking removal, deduplication, SSRF-safe HTTP client | **Real** |
| Pure-Python Okapi BM25 + role + trust + freshness + quality − spam ranking | **Real** |
| SQLite TTL search cache (role/freshness/source isolated, auth bypassed) | **Real** |
| `POST /inspect` & `POST /open` | **Placeholder** (HTTP `501` `unsupported` until Phase 4) |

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
- HTTPX, BeautifulSoup4 (`html.parser`), stdlib `sqlite3`
- Pytest (64 deterministic offline tests)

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

## Example `POST /find` Request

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

## Running Tests & Smoke Check

```bash
# macOS
.venv/bin/python -m pytest
.venv/bin/python scripts/smoke_test.py --base-url http://127.0.0.1:8000

# Windows
.venv\Scripts\python.exe -m pytest
.venv\Scripts\python.exe scripts\smoke_test.py --base-url http://127.0.0.1:8000
```

---

## Known Limitations

- No live search API key is set in `.env` right now; live external search requires either `source.search_url` or a configured fallback provider.
- `POST /inspect` and `POST /open` remain Phase 2 placeholders (`501`) until Phase 4.
- Ranking scores snippets/metadata until Phase 4 fetches full page content.
- Windows 10/11 and Intel macOS have **not** yet been tested on real hardware (macOS `arm64` verified).
