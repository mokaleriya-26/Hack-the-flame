# Official Benchmark Compatibility (`agent-search/1`)

Date: 2026-12-26
Sources fetched directly:
- https://hack.produck.dev/flame/benchmark
- https://hack.produck.dev/flame/run-benchmark.sh

Official runner saved at: **`scripts/run-benchmark.sh`** (also synced to `benchmarks/run-benchmark.sh`).

---

## 1. Prerequisites Verified

- **Bash:** `GNU bash, version 3.2.57(1)-release (arm64-apple-darwin26)` — OK
- **Node.js:** `v26.3.0` (requirement: `>= 22`) — OK
- **Actual server entry point:** `.venv/bin/python server.py --port 8787` (macOS) / `.venv\Scripts\python.exe server.py --port 8787` (Windows)

---

## 2. Important Live Runner Change Discovered

Re-fetching `https://hack.produck.dev/flame/run-benchmark.sh` showed an **official update** compared to the earlier copy downloaded in Phase 1:

- **Removed:** `PASS` (organizer-issued team pass)
- **Added (required for new `practice`/`final` runs):**
  - `TEAM_NAME` (1–80 chars, shown on leaderboard)
  - `EMAIL` (private contact email for organizers, not verified, unset before spawning engine)
- **Added in `POST /v1/runs`:** `event: "flame"`
- **Added rate-limit handling:** automatic `429 Retry-After` retry loop on `/steps` (up to 120s).
- **Published rate limits:** 3 submission attempts/min and 10/hour per IP; 2,400 step requests/min per run.
- **Run quota:** The same **team name and IP address** share **20 non-void practice runs** and **1 non-void final run**.
- **Finals window:** Opens Dec 26, 2026 at 12:30 UTC / 18:00 IST.

---

## 3. Field-by-Field Contract Verification (`agent-search/1`)

| Endpoint / Type | Official Spec | Our Implementation (`app/api/schemas/contract.py`) | Status |
| --- | --- | --- | --- |
| Contract ID | `"agent-search/1"` | `CONTRACT_VERSION = "agent-search/1"` | **Match** |
| Redirects | Forbidden (3xx = `unreachable`) | `redirect_slashes=False` | **Match** |
| Byte limits | `/find`, `/inspect`: 64 KiB · `/open`: 256 KiB | `ENDPOINT_BYTE_LIMITS` in `app/utils/limits.py` | **Match** |
| Timeouts | 20s default (60s large sources) | Configurable (`SEARCH_TIMEOUT_SECONDS=10`) | **Match** |
| `POST /find` request | `contract`, `query`, `role`, `freshness`, optional `source.search_url`, optional `account` | `FindRequest` | **Match** |
| `POST /find` response | `results[]` (0–10): `url` (http/https), `title`, `date` (`YYYY-MM-DD\|null`), `trust` (`0..1`), `why` (`<=300`) | `FindResponse` / `FindResult` | **Match** |
| `POST /inspect` request | `contract`, `url`, `query`, optional `account` | `InspectRequest` | **Match** |
| `POST /inspect` response | `outline[]` (0–200): `slice_id` (`1..200`), `kind` (`section\|table\|chart`), `title`, `tokens` (`>=0`); `warnings[]` | `InspectResponse` / `SliceSummary` | **Match** |
| `POST /open` request | `contract`, `url`, `slice_id`, optional `account` | `OpenRequest` | **Match** |
| `POST /open` response | `slice_id` (echoed), `kind`, `content`, `date` (`YYYY-MM-DD\|null`), `warnings[]` | `OpenResponse` | **Match** |
| `WarningItem` | `{ code: login_required\|not_found\|outdated\|injection\|partial\|other, detail <= 300 }` | `WarningItem` | **Match** |
| `ErrorResponse` | `{ error: { code: unsupported\|blocked\|not_found\|internal, message } }` | `ErrorResponse` / `ErrorDetail` | **Match** |
| `account` | `{ username, password, login_url, cookie }` — never log | `AccountCredentials` (`repr=False`, never logged, never cached, cookie origin-scoped) | **Match** |

---

## 4. Compatibility Fixes Made

1. **`app/api/schemas/contract.py` (`_validate_iso_date`):** Added `datetime.date.fromisoformat(...)` validation so impossible calendar dates like `2026-02-30` are rejected (previously regex-only).
2. **`app/api/schemas/contract.py` (`AccountCredentials`, `FreshnessFilter`, `SourceHint`):** Changed `extra="forbid"` to `extra="ignore"` so optional future benchmark hint fields on nested objects won't break parsing.
3. **`scripts/run-benchmark.sh` & `benchmarks/run-benchmark.sh`:** Downloaded fresh official runner with `TEAM_NAME`/`EMAIL` and `429 Retry-After` support.
4. **`tests/test_contract_schemas.py`:** Added assertion rejecting impossible calendar date `2026-02-30`.

---

## 5. Local Smoke Test (`MODE=check` on Port `8787`)

### Command
```bash
MODE=check \
  ENGINE_CMD=".venv/bin/python server.py --port 8787" \
  PORT=8787 \
  QUERY="Pine Harbor ferry weekend schedule" \
  bash scripts/run-benchmark.sh
```

### Actual Output
```text
Server URL:       http://127.0.0.1:8787
Health-check URL: http://127.0.0.1:8787/health
OpenAPI docs URL: http://127.0.0.1:8787/docs
INFO:     Started server process [8856]
INFO:     Waiting for application startup.
2026-12-26T13:04:54+0530 | INFO     | flame | Starting Hack the Flame Agent Search Engine v0.1.0 | contract=agent-search/1 | env=development | bind=127.0.0.1:8787
INFO:     Application startup complete.
INFO:     Uvicorn running on http://127.0.0.1:8787 (Press CTRL+C to quit)
2026-12-26T13:04:55+0530 | INFO     | flame.http | request_id=3a8fe1594226 method=POST path=/find status=501 duration_ms=2.06
INFO:     127.0.0.1:50481 - "POST /find HTTP/1.1" 501 Not Implemented
/find: expected a successful JSON reply
INFO:     Shutting down
INFO:     Waiting for application shutdown.
2026-12-26T13:04:55+0530 | INFO     | flame | Shutting down Hack the Flame Agent Search Engine
INFO:     Application shutdown complete.
INFO:     Finished server process [8856]
EXIT_CODE:1
```

**Status: Did NOT pass yet (`EXIT_CODE:1`) — honest expected result before Phase 4.**

### Exact Blockers Preventing `Engine smoke check passed.`
1. **`POST /find`:** `MODE=check` sends no `source.search_url`, and no fallback provider env var (`SEARCH_PROVIDER_URL`, `BRAVE_SEARCH_API_KEY`, or `TAVILY_API_KEY`) is configured in `.env`. Per project rules, `/find` refuses to fabricate fake results and returns HTTP `501` `unsupported`.
2. **`POST /inspect`:** Still a Phase 2 placeholder returning HTTP `501` `unsupported` (deferred to Phase 4).
3. **`POST /open`:** Still a Phase 2 placeholder returning HTTP `501` `unsupported` (deferred to Phase 4).

*(Note: Runner startup, port binding, JSON request serialization, middleware logging, and clean process-group shutdown all worked cleanly.)*

---

## 6. Test Suite Results

- `.venv/bin/python -m pytest` → **`65 passed, 1 warning in 1.31s`** (non-blocking `StarletteDeprecationWarning`).

---

## 7. Practice-Run Instructions (Do NOT Run Yet!)

Once **Phase 4** implements `/inspect` and `/open`, a fallback search provider is configured (or verified against a live `QUERY`), and `MODE=check` prints `Engine smoke check passed.`:

```bash
export ENGINE_CMD=".venv/bin/python server.py --port 8787"
export PORT=8787
MODE=practice \
  NAME="Your name" \
  TEAM_NAME="Your team" \
  EMAIL="you@example.com" \
  ENGINE_NAME="Flame Agent Search" \
  bash scripts/run-benchmark.sh
```

> **Quota reminder:** The same team name and IP share **20 non-void practice runs** and **1 non-void final run**. Do not submit a practice run until `MODE=check` passes cleanly.
