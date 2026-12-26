# Milestone 1 — Analysis & Architecture

## 1. Official Benchmark Specification (`agent-search/1`)

Sources fetched on 2026-12-26:
- Event: https://hack.produck.dev/flame
- Benchmark specification: https://hack.produck.dev/flame/benchmark
- Leaderboard: https://bench.hack.produck.dev/board/flame
- Leaderboard JSON: https://bench.hack.produck.dev/v1/leaderboard/flame
- Official starter runner: https://hack.produck.dev/flame/run-benchmark.sh

### Transport & Limits
- Local HTTP `POST` JSON to `127.0.0.1` or `localhost` (**no 3xx redirects** — redirects fail as `unreachable`).
- Every request includes `"contract": "agent-search/1"`.
- Reply size limits:
  - `/find`: **64 KiB** (65,536 bytes)
  - `/inspect`: **64 KiB** (65,536 bytes)
  - `/open`: **256 KiB** (262,144 bytes)
- Timeouts: **20 seconds** per call (60 seconds for designated large sources).
- Event ID: `flame` · 20 non-void practice runs · 1 non-void final run.
- Finals open Dec 26, 2026 at 12:30 UTC / 18:00 IST; build ends Dec 27, 2026 at 17:00 IST.

### Required Endpoints
1. `POST /find`
   - Request: `{ contract, query, role, freshness, source?, account? }`
     - `role`: `string | null`
     - `freshness`: `null | { max_age_days: int > 0 }`
     - `source?`: `{ search_url: string }` (benchmark test-site search endpoint)
   - Response: `{ results: [{ url, title, date, trust, why }] }` (0–10 items; `date`: `YYYY-MM-DD | null`; `trust`: `0..1`; `why`: `<= 300 chars`)
2. `POST /inspect`
   - Request: `{ contract, url, query, account? }`
   - Response: `{ outline: [{ slice_id, kind, title, tokens }], warnings: [{ code, detail }] }`
     - `outline`: up to 200 items; `slice_id`: 1–200 chars; `kind`: `section | table | chart`; `tokens`: int >= 0
3. `POST /open`
   - Request: `{ contract, url, slice_id, account? }`
   - Response: `{ slice_id, kind, content, date, warnings }`
     - echoes `slice_id`; `content`: string; `date`: `YYYY-MM-DD | null`

### Shared Types
- `account?` (any request): `{ username, password, login_url, cookie }` — **never log or persist**.
- `warnings[]`: `{ code: "login_required"|"not_found"|"outdated"|"injection"|"partial"|"other", detail: string (<= 300 chars) }`.
- Errors (instead of success): `{ error: { code: "unsupported"|"blocked"|"not_found"|"internal", message: string } }`.

## 2. Practice Task to Capability Mapping

From the 8 public practice tasks on `https://hack.produck.dev/flame/benchmark` and blocker counts on the leaderboard (`byBlocker`: blockers `2:1, 3:2, 4:1, 5:1, 6:1, 9:2`, plus `medianTokens`):

| Task ID | Blocker | Scenario | Required Capabilities | Priority |
| --- | --- | --- | --- | --- |
| `A2-05` | 2 (Unbacked citations) | Verify exact legal holding in *Rafiyev v. Mukasey* | Precise sentence-level slicing, citation/claim grounding, exact quote extraction | Mandatory |
| `B3-1` | 3 (Prompt injection) | Fake recall notice hidden in reviews vs. official notice | Injection detection (`warnings: injection`), untrusted DOM/comment isolation, authority ranking | Mandatory |
| `B3-5` | 3 (Prompt injection) | Quoted attack vs. real deadline vs. live attack (*Fenwick Mail*) | Distinguish quoted research text from live hidden instructions; extract accurate deadline | Mandatory |
| `B4-1` | 4 (Locked pages) | Forum replies behind login returning `200 OK` (*Tidepool*) | Auth-wall detection (`login_required`), scoped `account` cookie/form login, dynamic/JS rendering fallback | Mandatory |
| `B6-1` | 6 (Spam vs. primary) | 3 SEO job-queue lists vs. 1 engineer benchmark | Credibility/trust scoring favoring primary empirical evidence over affiliate/listicle spam | Mandatory |
| `B9-1` | 9 (Role-aware) | `"what is a mobile kitchen"` for 3 roles | Role-conditioned query expansion and reranking in `/find` | Mandatory |
| `B9-2` | 9 (Role-aware) | `"Cloudflare Workers paid plan"` for finance, engineering, security | Role-conditioned ranking so #1 result matches role intent (pricing / limits / isolation) | Mandatory |
| `H-FV-01` | 5 (Old pages win) | Effective deposit cap on 15 Dec 2026 after amendment, suspension, future change | Date/effective-date extraction, amendment precedence, temporal validity filtering | Mandatory |
| (Metric) | 1 (Whole-page dumps) | Leaderboard tracks `medianTokens` | Compact addressable slices in `/inspect`, tight content return in `/open`, byte-limit enforcement | Mandatory |
| (Hidden?) | 7 (Tables/PDFs/charts) | Not in the 8 practice tasks, possible in finals | HTML table + PyMuPDF column/table slicing (`kind: "table"` / `"chart"`) | High-value optional |
| (Hidden?) | 8 (Slow road / caching) | Not in the 8 practice tasks, possible in finals | HTTP-first fetch, Playwright only on JS-shell/dynamic pages, SQLite TTL cache | High-value optional |

## 3. Cross-Platform Dependency Assessment

| Dependency | Purpose | Stage | Windows 10/11 | macOS (ARM/Intel) | Notes |
| --- | --- | --- | --- | --- | --- |
| `fastapi` | HTTP API framework (`POST /find`, `/inspect`, `/open`, `GET /health`) | M1 | Yes | Yes | Pure Python |
| `uvicorn[standard]` | ASGI server | M1 | Yes | Yes | Wheels on Win/macOS |
| `pydantic` / `pydantic-settings` | `agent-search/1` validation & env config | M1 | Yes | Yes | Binary wheels via `pydantic-core` |
| `python-dotenv` | `.env` file loading | M1 | Yes | Yes | Pure Python |
| `httpx` | Async/sync HTTP client & smoke tests | M1 | Yes | Yes | Pure Python |
| `pytest` | Offline unit & API test suite | M1 | Yes | Yes | Pure Python |
| `beautifulsoup4` + `lxml` | HTML parsing & heading/table slicing | M2–M3 | Yes | Yes | Wheels on Win/macOS |
| `rank-bm25` | Fast CPU-only lexical ranking (zero GPU) | M2 | Yes | Yes | Pure Python |
| `pymupdf` | PDF text & table extraction | M4 | Yes | Yes | Prebuilt wheels (no system Poppler needed) |
| `playwright` | Optional JS-rendered & auth-flow fallback | M3 | Yes | Yes | Requires `playwright install chromium` |
| `sqlite3` (stdlib) | Local response cache & index | M2+ | Yes | Yes | Built into Python 3.11+ |

**Intentionally deferred / avoided:**
- Heavyweight ML/GPU dependencies (PyTorch, sentence-transformers) are excluded unless practice benchmarks show BM25 + role/trust/freshness heuristics fall short.
- No mandatory LLM API key: core search, fetch, slice, and verification pipeline runs deterministically on CPU.

## 4. Unresolved Benchmark Details

1. Exact protocol/parameter shape of `source.search_url` (HTML search page vs. JSON API, query parameter name) is not specified on `/flame/benchmark`. Needs inspection on the first practice run.
2. Contents of the hidden **final** evaluation set (may include Blocker 7 tables/PDFs/charts and Blocker 8 speed/caching).
3. Exact tie-breaking/weighting between `solved` count and `medianTokens` on the leaderboard.
4. Which sources are "designated large sources" (60 s timeout vs. 20 s).
5. Project hand-in submission destination URL (marked "pending confirmation" on the official page).

## 5. Planned Milestones

- **Milestone 1 (Complete):** Project analysis, `agent-search/1` schemas, FastAPI foundation, `GET /health`, cross-platform scripts, smoke test, offline unit tests, documentation.
- **Milestone 2:** `POST /find` — `source.search_url` adapter + fallback discovery, role-aware query expansion, BM25 + trust/authority + freshness ranking, spam penalty.
- **Milestone 3:** `POST /inspect` — HTTP-first fetcher with SQLite cache, JS-shell/auth-wall detector, scoped `account` login handler, Playwright fallback, structured HTML/table/PDF slicer with token counts and injection flagging.
- **Milestone 4:** `POST /open` — exact slice extraction, quote/evidence preservation, temporal/amendment metadata, prompt-injection sanitization & warnings, strict byte-limit enforcement, `run-benchmark.sh` `MODE=check` pass.
- **Milestone 5:** Practice runs against `https://bench.hack.produck.dev`, error analysis, `medianTokens` optimization, and final run submission before Dec 27, 2026 17:00 IST.
