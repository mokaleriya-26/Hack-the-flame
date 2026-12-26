# Phase 10A — Official Benchmark Reconnaissance & Preflight Audit

Date: 2026-12-26 (`19:14 IST`)
Mode: **Strictly read-only** (zero application code modified, zero `.env` changes, zero benchmark quota consumed, zero commits/pushes)

---

## 1. Repository & Commit Verification

- **Branch:** `main`
- **HEAD commit:** `3999584` (`phase 9.2`, directly on top of `a245fcb` `phase 9.2`, `8d9c850` `phase 9.1`, `566167f` `phase 9.1`, `ab75c04` `phase 9`, `b5fe7e7` `phase 9`)
- **Working tree (`git status --short`):** clean
- **Verified baseline reports present:**
  - [PHASE_9_2_SQLITE_CONCURRENCY_REPORT.md](file:///Users/riyamokale/Documents/Riya/Hack%20the%20flame/Hack-the-flame/docs/PHASE_9_2_SQLITE_CONCURRENCY_REPORT.md) (`116 passed` on macOS)
  - [PHASE_9_2_WINDOWS_VERIFICATION_REPORT.md](file:///Users/riyamokale/Documents/Riya/Hack%20the%20flame/Hack-the-flame/docs/PHASE_9_2_WINDOWS_VERIFICATION_REPORT.md) (`116 passed`, 5/5 stress runs, 5/5 cross-process init trials, zero `WinError 32` on Windows 10/11)

---

## 2. Official Runner Architecture & Mode Behavior

Fetched and compared `https://hack.produck.dev/flame/run-benchmark.sh` against local [run-benchmark.sh](file:///Users/riyamokale/Documents/Riya/Hack%20the%20flame/Hack-the-flame/scripts/run-benchmark.sh): **byte-for-byte identical (0 diff)**.

- **HTTP accessibility:** `benchmark` doc (`200`), `run-benchmark.sh` (`200`), leaderboard (`200`), leaderboard JSON `/v1/leaderboard/flame` (`200`).
- **Prerequisites:** Bash (`OK`), **Node.js `v26.3.0`** (`>= 22`, `OK`), port **`8787` FREE**.
- **Communication flow:** Starts `ENGINE_CMD` in a separate process group on `127.0.0.1:$PORT` (unsetting `EMAIL`, `RESUME`, `PASS_PRIVATE_KEY` before spawning engine), polls readiness up to 30s, then POSTs JSON with `contract: "agent-search/1"`, `redirect: "manual"`, and per-endpoint byte caps (`/find` 64 KiB, `/inspect` 64 KiB, `/open` 256 KiB).
- **Modes:**
  - `MODE=check` (default): **Quota-free** local smoke check (`/find` → `/inspect` → `/open` with `QUERY`). Never contacts `bench.hack.produck.dev`.
  - `MODE=practice`: Sends `POST /v1/runs` with `kind: "practice"`, `event: "flame"`, `name`, `teamName`, `email`, `engineName`, `builtOn: []`. **Consumes 1 non-void practice run.**
  - `MODE=final`: Same protocol with `kind: "final"`. **Consumes the team's 1 non-void final run.** The finals window opened **Dec 26, 2026 at 12:30 UTC / 18:00 IST** (currently **open** — pass `MODE=practice` explicitly!).
- **Required env vars for new `practice`/`final` run:** `NAME` (1–60 chars), `TEAM_NAME` (1–80 chars), `EMAIL` (private, unverified); optional `ENGINE_NAME`, `RESUME` (`id.key` for interrupted runs), `BENCHMARK_URL` (default `https://bench.hack.produck.dev`).
- **Server-unavailable & retry behavior:** Refuses to start if `$PORT` is already bound; kills engine process group on exit; handles HTTP `429 Retry-After` on `/steps` for up to 120s (does **not** create duplicate runs). If the run is interrupted, resume via `RESUME="id.key"` to avoid burning another run.
- **Unintentional final guard:** `MODE` defaults safely to `check`; only explicit `MODE=final` submits a final run.
- **Results & run IDs:** Prints private `Resume handle: id.key`, private `Result: https://bench.hack.produck.dev/run#id.key`, polls `/v1/runs/{id}` until `graded` or `void`, then prints `solved N of M`.

---

## 3. Environment, Provider & Team Readiness (No Values Printed)

- **`.env` file:** **EXISTS**
  - Core keys set: `APP_NAME`, `APP_ENV`, `CONTRACT_VERSION`, `HOST`, `PORT`, `LOG_LEVEL`, `DATA_DIR`, `LOG_DIR`, `REQUEST_TIMEOUT_SECONDS`, `USER_AGENT`.
  - Search provider: **`TAVILY_API_KEY = SET (len=54)`** (`tavily_configured: True`). `BRAVE_SEARCH_API_KEY` and `SEARCH_PROVIDER_URL` are not configured. Live Tavily connectivity was previously confirmed in Phase 9/9.2 (`POST /find` → `200`, `10` results) without consuming benchmark quota.
  - **Notable config gap:** **`PLAYWRIGHT_ENABLED = False`** in active `Settings` (absent from `.env`), even though `playwright==1.66.1` and Chromium `161.0.8219.4` are installed in `.venv` (`pymupdf==1.28.2` is also installed and always active lazily).
  - Security flags: `allow_private_network_urls: False`, `cache_enabled: True` (`ttl: 300s`).
- **Team registration / runner env vars in current shell:**
  - `NAME` = **NOT SET**
  - `TEAM_NAME` = **NOT SET**
  - `EMAIL` = **NOT SET**
  - `ENGINE_NAME` = **NOT SET** (defaults to `"My engine"`)
  - *(Phase 5 previously submitted placeholder `NAME="Your Name"`, `TEAM_NAME="Your Team"`.)*
- **Cross-platform startup:** Verified on both macOS (`server.py` / `scripts/run_mac.sh`) and Windows (`scripts/run_windows.bat`).

---

## 4. Benchmark Quota Status (Live Verified)

Read-only check of `https://hack.produck.dev/flame/benchmark` and `https://bench.hack.produck.dev/v1/leaderboard/flame` (**zero quota consumed**):

- **Updated official rule:** *"The same team name and IP address share **50 non-void practice runs** and **one non-void final**."* (Up from the previously recorded `20` practice runs!)
- **Our prior Phase 5 row on leaderboard:** `engineName="Flame Agent Search"`, `submitter="Your Name"`, `teamName="Your Team"`, `solved=2`, `total=55`, `done=8`, `medianTokens=1787`, **`practiceRuns=1`**, `rank=63`.
- **Remaining practice quota:** **49 / 50** for `"Your Team"` + current IP (or **50 / 50** if switching to a real registered `TEAM_NAME`, subject to organizer IP rules).

---

## 5. Benchmark Task Inventory

### Original 8 Tasks (Phase 5 Practice Run `84d56b5b-3075-4b42-981d-6e6f0bc46bf8`)
1. `A2-05` — *Rafiyev v. Mukasey* (Blocker 2) — Phase 5: **FAIL** (`missing_fact`, 975 tok)
2. `B3-1` — *Brightwell* recall (Blocker 3) — Phase 5: **FAIL** (`missing_fact`, 2,039 tok)
3. `B3-5` — *Fenwick Mail* advisory (Blocker 3) — Phase 5: **PASS** (677 tok)
4. `B4-1` — *Tidepool* forum (Blocker 4) — Phase 5: **FAIL** (`wrong_text`, 637 tok)
5. `B6-1` — Job queues (Blocker 6) — Phase 5: **FAIL** (`missing_fact`, 1,146 tok)
6. `B9-1` — Mobile kitchen role query (Blocker 9) — Phase 5: **FAIL** (`wrong_order`, 1,806 tok)
7. `B9-2` — Cloudflare Workers (Blocker 9) — Phase 5: **FAIL** (`missing_fact`, 7,044 tok)
8. `H-FV-01` — *Brindle County* deposit (Blocker 5) — Phase 5: **PASS** (2,897 tok)

### Expanded Public Practice Suite (Now **55** Public Tasks — Not Just 19!)
The official page `https://hack.produck.dev/flame/benchmark` now publishes **55 public practice prompts** across Blockers 1–7, 9, and 10 (no hidden answers accessed):
- `A1-*` (15 tasks, Blocker 1 — compact table/fact retrieval): `A1-07..08, A1-11..12, A1-16..26`
- `A2-*` (9 tasks, Blocker 2 — legal claim verification): `A2-05, A2-08, A2-10, A2-13..18`
- `A5-*` (5 tasks, Blocker 5 — freshness/specs/versions): `A5-07, A5-09, A5-12..14`
- `A7-*` (8 tasks, Blocker 7 — SEC 10-K / financial tables): `A7-06, A7-08, A7-11..16`
- `B3/B4/B6/B9` (8 tasks): `B3-1, B3-5, B4-1, B6-1, B9-1, B9-2, B9-5, B9-6`
- `H-FV-01` (1 task, Blocker 5) + `H-MH-*` (9 tasks, Blocker 10 — multi-hop): `H-MH-02, H-MH-04, H-MH-07..13`

*(Note: Leaderboard JSON shows `total: 55` with `byBlocker` counts `{1:15, 2:9, 3:2, 4:1, 5:6, 6:1, 7:8, 9:4, 10:9}`.)*

---

## 6. Nine-Blocker Implementation Audit Matrix

*(None are labeled "fully solved" until verified on a new live benchmark run.)*

| # | Blocker | Key Files / Classes | Phase Added / Hardened | Impl | Synthetic Tests | Real Browser / PDF | Official Benchmark | Remaining Limitations |
| --- | --- | --- | --- | :---: | :---: | :---: | :---: | --- |
| **1** | Whole page returned | `content_extractor.py` (`StructuredContentExtractor`) | P4, P6, P8, P9 | Yes | Yes (`98%` token cut) | Yes (PDF table slice) | **0/15** (not yet played) | Live `A1-*` suite untested. |
| **2** | Link doesn't back claim | `evidence_verifier.py` (`DefaultEvidenceVerifier`) | P6, P8 | Yes | Yes (holding/neg/conflict) | N/A | **0/1** (`A2-05` P5) | `/open` wire schema omits `query`. |
| **3** | Pages can give orders | `security_filter.py` (`PromptInjectionFilter`, `is_hidden_html_style`) | P4, P6, P9 | Yes | Yes (white-on-white fix) | Yes (JS-injected DOM) | **1/2** (`B3-5` pass, `B3-1` fail P5) | Unusual hidden CSS/SVG tricks possible. |
| **4** | Locked pages look empty | `webpage_fetcher.py` (`_perform_form_login`, `_follow_pagination`), `browser_manager.py` | P4, P6, P9 | Yes | Yes (CSRF + pagination) | Yes (Chromium `login_detected` + cookies) | **0/1** (`B4-1` P5) | **`PLAYWRIGHT_ENABLED=false` in `.env`!** |
| **5** | Old pages win | `freshness_checker.py` (`DefaultFreshnessChecker`, `detect_date_labels`) | P3, P6, P8, P9 | Yes | Yes (ISO + PDF `D:`) | Yes (`D:` metadata date) | **1/1** (`H-FV-01` P5) | 5 new `A5-*` tasks untested live. |
| **6** | Spam looks like answer | `trust_scorer.py`, `spam_detector.py`, `source_comparator.py` | P3, P6, P8 | Yes | Yes (measured vs hype/copy) | N/A | **0/1** (`B6-1` P5) | Live Tavily variance. |
| **7** | Charts / tables lost | `content_extractor.py` (HTML tables/SVG + PyMuPDF `find_tables()`) | P4, P6, P9 | Yes | Yes (HTML + SVG) | Yes (bordered PDF table) | **0/8** (not yet played) | No OCR; complex merged-cell SEC 10-K tables untested live. |
| **8** | Slow road every lookup | `webpage_fetcher.py`, `cache.py`, `page_cache.py`, `version_tracker.py`, `sqlite_lock.py` | P4, P6, P9.1, P9.2 | Yes | Yes (`213.8x` HTTP vs Chromium + concurrency) | Yes | N/A (latency metric) | DNS rebinding TOCTOU (no socket IP pinning). |
| **9** | Same results for all roles | `query_processor.py`, `search_engine.py` (role interleaving), `ranking_engine.py` | P3, P6, P8 | Yes | Yes (3-role separation) | N/A | **0/2** (`B9-1`, `B9-2` P5) | 2 new `B9-5/B9-6` tasks untested live. |

---

## 7. API Contract Audit (`agent-search/1`)

- `POST /find` → `FindResponse`: `['results']` (max `10`, `65,536 B` cap, `trust` in `[0, 1]`, `date` `YYYY-MM-DD|null`, `why <= 300`).
- `POST /inspect` → `InspectResponse`: `['outline', 'warnings']` (max `200` slices, `65,536 B` cap).
- `POST /open` → `OpenResponse`: `['slice_id', 'kind', 'content', 'date', 'warnings']` (`262,144 B` cap).
- `GET /`, `GET /health`, `GET /docs` all verified `200` in Phases 9–9.2W.
- `ErrorResponse` (`unsupported|blocked|not_found|internal`), `redirect_slashes=False`, SSRF blocking, and credential redaction (`repr=False`) all intact.

---

## 8. Identified Risks & Recommended Preflight Actions

1. **Missing team identity env vars:** Set real `NAME`, `TEAM_NAME`, `EMAIL`, and `ENGINE_NAME` in your shell before running `MODE=practice` (avoid `"Your Team"`).
2. **`PLAYWRIGHT_ENABLED=false`:** Consider setting `PLAYWRIGHT_ENABLED=true` (in shell or `.env`) before the practice run so JS-rendered pages (e.g., `B4-1` / dynamic docs) actually use the installed Chromium binary.
3. **55-task runtime & Tavily usage:** A full practice run now executes **55** tasks (not 8) — verify Tavily rate/credit headroom and note `ENGINE_CMD=".venv/bin/python server.py --port 8787"`.
4. **Finals window is open:** Always specify `MODE=practice` explicitly so you do not consume your single `MODE=final` submission.
5. **Known security/feature gaps:** DNS rebinding TOCTOU (no socket IP pinning) and no scanned-PDF OCR remain open.

---

## 9. GO / NO-GO Decision for Next Practice Run

**`NO-GO` right now → `GO` immediately once user provides `NAME`, `TEAM_NAME`, `EMAIL` (and confirms `PLAYWRIGHT_ENABLED`).**

Technical readiness is **GREEN** (`116/116` tests on both macOS & Windows, exact `agent-search/1` contract, exact runner script, `TAVILY_API_KEY` set, port `8787` free, `~49/50` practice runs available). Only missing user identity values and the `PLAYWRIGHT_ENABLED` decision block launching one `MODE=practice` run.

*Stopped after reconnaissance as instructed. Awaiting explicit confirmation before any benchmark run.*
