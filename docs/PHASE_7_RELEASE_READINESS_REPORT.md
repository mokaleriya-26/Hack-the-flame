# Phase 7 — Release Readiness Report

Date: 2026-12-26
Status: **Complete**
Decision: **`READY WITH KNOWN LIMITATIONS`**

---

## A. Environment

- **OS:** macOS `27.2.0` (`Darwin Kernel 27.2.0`, `RELEASE_ARM64_T8132`)
- **Architecture:** `arm64`
- **Python:** `3.11.14` (`.venv/bin/python`)
- **Branch:** `main`
- **Base commit:** `cac410c` (*Complete Phase 6 intelligence and security implementation*) + uncommitted Phase 6/7 working-tree updates (all preserved)

---

## B. Validation Results

| Check | Status | Actual Output / Evidence |
| --- | --- | --- |
| Python compilation (`compileall`) | **PASS** | `.venv/bin/python -m compileall -q app tests scripts server.py` → exit `0` |
| Full pytest suite (macOS) | **PASS** | **`85 passed, 1 warning in 1.76s`** (`0 failed, 0 skipped`; non-blocking `StarletteDeprecationWarning` on `TestClient` recommending `httpx2`) |
| Windows runtime execution | **PENDING (not tested here)** | macOS host only; static audit passed (`pathlib`, UTF-8, `certifi`, `.bat` scripts reviewed). Run checklist below on Windows 10/11. |
| Live API smoke test (port `8772`, live Tavily) | **PASS** | `GET /` `200`, `GET /health` `200`, `GET /docs` `200`, `POST /find` `200` (`3,254 B`), `POST /inspect` `200` (`388 B`), `POST /open` `200` (`1,103 B`) |
| Official `MODE=check` (port `8787`) | **PASS** | `/find` `200` (`2.03 ms` cache hit) → `/inspect` `200` (`1,971.39 ms`) → `/open` `200` (`2.43 ms` slice cache hit) → **`Engine smoke check passed.`** (`EXIT_CODE:0`) |
| Benchmark quota spent | **NONE** | Neither `MODE=practice` nor `MODE=final` was executed. |
| Optional Playwright | **Mocked only (NOT installed)** | `playwright` absent from `.venv`; lazy-import fallback verified + mocked `page.route` SSRF abort test passed (`test_phase7_audit.py`). Real Chromium browser execution **not tested**. |
| Optional PyMuPDF (`fitz`) | **Fallback only (NOT installed)** | `pymupdf` absent from `.venv`; graceful `partial` warning verified. Real PDF parsing **not tested**. |

> **Note:** `MODE=check` validates transport, contract compliance, and end-to-end `/find` → `/inspect` → `/open` reachability — it does **not** prove benchmark accuracy across the 8 practice tasks.

---

## C. API Contract (`agent-search/1`)

- All official routes (`POST /find`, `POST /inspect`, `POST /open`) plus `GET /`, `GET /health`, `GET /docs`, `GET /openapi.json` verified.
- Exact top-level response fields enforced by automated test (`test_wire_contract_schemas_have_no_internal_field_leaks`):
  - `FindResponse`: `{"results"}` · `FindResult`: `{"url", "title", "date", "trust", "why"}`
  - `InspectResponse`: `{"outline", "warnings"}` · `SliceSummary`: `{"slice_id", "kind", "title", "tokens"}`
  - `OpenResponse`: `{"slice_id", "kind", "content", "date", "warnings"}` (`query` is **not** required on `OpenRequest`)
- No internal-only fields leaked; no 3xx redirects (`redirect_slashes=False`).
- Live response sizes are tiny relative to official limits:
  - `/find`: `3,254 B` / `65,536 B` (**5.0%**)
  - `/inspect`: `388 B` / `65,536 B` (**0.6%**)
  - `/open`: `1,103 B` / `262,144 B` (**0.4%**)
- Error envelope `{ "error": { "code", "message" } }` verified across `400`, `403`, `404`, `501`, `502`.

---

## D. Security Audit

- **Outbound HTTP:** Confirmed via repository grep that **all** outbound HTTP calls flow through `SafeHttpClient` (`app/utils/safe_http.py`).
- **SSRF & redirects:** Blocks localhost, RFC1918/loopback/link-local/cloud metadata IPs, DNS resolution to blocked IPs, and unsupported schemes; manually revalidates every redirect hop.
- **Playwright route guard:** `page.route("**/*", _guard_route)` aborts unsafe subresource/navigation requests (`blockedbyclient`) — verified via mocked test in `tests/test_phase7_audit.py`.
- **Form login (`_perform_form_login`):** Strictly same-origin for `login_url`, redirects, and `action_url`; never re-POSTs credentials on redirect; CSRF hidden inputs preserved; never logs credentials, cookies, or CSRF tokens.
- **Pagination (`_follow_pagination`):** Same-origin only, SSRF-validated, loop-guarded (`visited`), capped at `MAX_PAGINATION_PAGES=5`.
- **Log redaction (`app/utils/logging.py`):** Scrubs `password`, `cookie`, `set-cookie`, `authorization`, `api_key`, `csrf_token`, `session_id`, `sid`, `secret`, `token`, `pass`.
- **Prompt injection & suspicious links:** Hidden HTML/comments stripped with `injection` warnings; visible directives warned without deleting quoted research; `/find` scans titles/snippets/metadata/URLs; HTML anchors scanned for `javascript:`/`data:`/`file:`, embedded credentials, phishing patterns, unsafe redirects, and hidden anchors.
- **SQLite cache & version history:** Parameterized queries only (no SQL injection); authenticated/private pages excluded from both `page_cache` and `page_versions`; sensitive metadata keys stripped; WAL sidecars now gitignored.
- **Remaining security concern:** Non-standard client-side auth or DNS rebinding between validation and TCP connect (inherent TOCTOU limitation of Python `httpx` without custom socket pinning).

---

## E. Benchmark Failure Audit (8 Original Practice Tasks)

Full task-by-task matrix saved in [PHASE_7_BENCHMARK_FAILURE_AUDIT.md](PHASE_7_BENCHMARK_FAILURE_AUDIT.md).

Summary of expected support (unverified live until next `MODE=practice` run):
- **Previously passing:** `B3-5` (prompt injection), `H-FV-01` (temporal/effective dates) — preserved and strengthened.
- **Substantially upgraded:** `B9-2` (fragment stripping, official-domain boost, BM25/IDF outline ranker), `B6-1` (empirical benchmark boost vs. listicles, table chunking), `A2-05` (legal holding slicing + exact quote verifier), `B3-1` (notice vs. review provenance + `lot_id_mismatch`), `B4-1` (CSRF form login + same-origin pagination), `B9-1` (disjoint role profiles + balanced role discovery).
- **Unknowns remaining:** Live Tavily variance (`B9-1`/`B9-2`), live `iir`/`brightwell` DOM quirks (`A2-05`/`B3-1`), and whether `B4-1` requires JS execution beyond HTTP form login.

---

## F. Performance & Storage

- `SourceComparator` operates strictly on already-retrieved `/find` candidate metadata — **zero extra HTTP requests**.
- `PageVersionTracker` enforces `max_versions_per_url=20` and `max_snapshot_chars=60_000` (verified by `test_version_tracker_enforces_retention_cap`).
- Verified live `data/cache.db` integrity after Phase 6/7 runs:
  - `search_cache`: `16` rows · `page_cache`: `22` rows · `slice_cache`: `121` rows · `page_versions`: `2` rows.
- All response byte caps enforced gracefully (trailing item/slice trimming for `/find` & `/inspect`; truncation + `partial` warning for `/open`).
- Slice cache hits deliver `/open` in **~2.4 ms** locally; no accidental full-page dumps on slice requests.

---

## G. Phase 7 Fixes Made (Low-Risk, Verified)

1. `.gitignore`: added `data/*.db-shm` and `data/*.db-wal` so SQLite WAL sidecars aren't tracked.
2. `app/api/routes/find.py`: fixed stale OpenAPI `501` description (`Phase 2 placeholder` → missing search provider config).
3. `README.md`: fixed broken link to nonexistent `PHASE_6_IMPLEMENTATION_REPORT.md`; added `/inspect` & `/open` examples, optional Playwright/PyMuPDF install steps, `data/cache.db` + `page_versions` note, troubleshooting section, and links to Phase 6/7 docs.
4. `tests/test_phase7_audit.py`: added 3 targeted tests (strict wire-contract schema check, `PageVersionTracker` retention cap enforcement, and mocked `PlaywrightBrowserManager` `page.route` SSRF abort verification).
5. Documentation created: `docs/PHASE_7_INITIAL_AUDIT.md`, `docs/PHASE_7_BENCHMARK_FAILURE_AUDIT.md`, `docs/PHASE_7_RELEASE_READINESS_REPORT.md`.

---

## H. Known Limitations

1. **Windows 10/11 runtime validation pending** for the latest uncommitted Phase 6/7 changes (macOS `arm64` verified only).
2. **Playwright & PyMuPDF not installed** in this macOS `.venv`; real browser rendering and real PDF extraction are unverified.
3. **No fresh `MODE=practice` run executed** yet; Phase 6/7 improvements over Phase 5's `2 / 8` score are unmeasured live.

---

## I. Release Readiness Decision

### **`READY WITH KNOWN LIMITATIONS`**

The backend is stable, contract-compliant, security-audited, fast, and passes **85/85 offline tests**, **live API smoke tests across all 6 endpoints**, and **official `MODE=check`** on macOS `arm64`. It is ready to run the next `MODE=practice` benchmark once you commit the pending Phase 6/7 changes (and optionally run the Windows checklist below if deploying/running from Windows).

---

## J. Exact Next Steps (Not Executed)

1. **On Windows 10/11 (optional verification checklist):**
   ```bat
   scripts\setup_windows.bat
   .venv\Scripts\python.exe -m compileall -q app tests scripts server.py
   .venv\Scripts\python.exe -m pytest
   scripts\run_windows.bat
   ```
   Verify `GET /`, `GET /health`, `GET /docs`, `POST /find`, `POST /inspect`, `POST /open`, and confirm restart preserves `data\cache.db`.
2. **Optional extras (only if needed for JS-only SPAs or PDFs):**
   ```bash
   .venv/bin/python -m pip install pymupdf playwright
   .venv/bin/python -m playwright install chromium
   ```
3. **Commit Phase 6/7 changes** to `main` so Windows and macOS stay in sync.
4. **Run your next `MODE=practice` benchmark** (with your real `TEAM_NAME` and `EMAIL` — 19 practice runs remain!) to measure real score improvement from Phase 5's `2 / 8`.
