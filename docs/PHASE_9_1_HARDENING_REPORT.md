# Phase 9.1 — Cross-Platform Hardening Report

Date: 2026-12-26
Branch: `main`
Base commit: `ab75c04` (`phase 9`, parent `b5fe7e7`, grandparent `1775ff3`)
Benchmark quota consumed: **ZERO** (no `MODE=practice`, no `MODE=final`, no leaderboard submission)

## A. Environment

- **Executed OS:** macOS `27.2.0` (`arm64`, Darwin)
- **Python:** `3.11.14`
- **Branch / HEAD:** `main` at `ab75c04` (note: Phase 9.1 prompt cited `b5fe7e7`; HEAD has one subsequent `phase 9` commit `ab75c04` — preserved untouched)
- **Initial `git status`:** clean
- **Final `git status`:** modified `app/utils/cache.py`, `app/utils/page_cache.py`, `app/core/version_tracker.py`, `tests/test_phase9_real_pdf.py`; added `tests/test_phase9_1_sqlite_lifecycle.py` and `docs/PHASE_9_1_HARDENING_REPORT.md` (no commits or pushes)

---

## B. Changes

### Issue A — Explicit SQLite connection closing (WinError 32 fix)
Full-repository grep (`sqlite3`, `connect(`, `as conn`) confirmed all SQLite connections live in exactly 3 modules (`10` call sites + `3` `_connect()` helpers):

1. [cache.py](file:///Users/riyamokale/Documents/Riya/Hack%20the%20flame/Hack-the-flame/app/utils/cache.py): wrapped `get`, `set`, and `clear_expired` with `with closing(self._connect()) as conn, conn:` (preserving commit/rollback, WAL mode, schema, timeout `5.0s`, and parameterized SQL).
2. [page_cache.py](file:///Users/riyamokale/Documents/Riya/Hack%20the%20flame/Hack-the-flame/app/utils/page_cache.py): wrapped `get_page`, `set_page`, `get_slice`, and `set_slices` with `with closing(self._connect()) as conn, conn:`.
3. [version_tracker.py](file:///Users/riyamokale/Documents/Riya/Hack%20the%20flame/Hack-the-flame/app/core/version_tracker.py): wrapped `get_latest`, `list_versions`, and `record_observation` with `with closing(self._connect()) as conn, conn:`.

**Additional lifecycle defect found & fixed:** In all 3 modules' `_connect()` helpers, if `PRAGMA journal_mode=WAL;` or `CREATE TABLE ...` raised an exception during initialization, the newly opened `sqlite3.Connection` leaked before returning to the caller. Each `_connect()` now guards setup with `try: ... except Exception: conn.close(); raise`.

### Issue B — Optional PyMuPDF import in test collection
- [test_phase9_real_pdf.py](file:///Users/riyamokale/Documents/Riya/Hack%20the%20flame/Hack-the-flame/tests/test_phase9_real_pdf.py#L8-L10): replaced bare `import pymupdf` with `pymupdf = pytest.importorskip("pymupdf")`.
- Audited [test_phase9_real_browser.py](file:///Users/riyamokale/Documents/Riya/Hack%20the%20flame/Hack-the-flame/tests/test_phase9_real_browser.py#L16): already uses `pytest.importorskip("playwright.async_api")`.

### New regression tests
- Added [test_phase9_1_sqlite_lifecycle.py](file:///Users/riyamokale/Documents/Riya/Hack%20the%20flame/Hack-the-flame/tests/test_phase9_1_sqlite_lifecycle.py) (`4` tests, no sleeps, retries, or forced `gc`):
  1. `test_sqlite_connections_closed_on_success_for_all_stores`
  2. `test_sqlite_connections_closed_on_query_and_init_exceptions`
  3. `test_sqlite_wal_mode_unicode_path_persistence_and_immediate_cleanup`
  4. `test_sqlite_multithreaded_concurrent_access_and_cleanup`

---

## C. Test Results (Executed on macOS `3.11.14`)

- **Compileall:** `.venv/bin/python -m compileall -q app tests scripts server.py` → **exit code 0**
- **Pip check:** `.venv/bin/python -m pip check` → **`No broken requirements found.`**
- **Configuration A — Full pytest WITH optional deps (`pymupdf==1.28.2`, `playwright==1.66.1`):**
  - **`112 passed, 1 warning in 12.74s`** (`108` baseline + `4` new SQLite lifecycle tests)
  - Warning: pre-existing `StarletteDeprecationWarning` (`httpx` with `starlette.testclient`)
- **Focused SQLite lifecycle:** `tests/test_phase9_1_sqlite_lifecycle.py` → **`4 passed, 1 warning in 0.08s`**
- **Focused PDF:** `tests/test_phase9_real_pdf.py` → **`5 passed, 1 warning in 0.16s`**
- **Focused Browser:** `tests/test_phase9_real_browser.py` → **`2 passed, 1 warning in 10.13s`**
- **Configuration B — Clean isolated temp venv WITHOUT `pymupdf` or `playwright` (`requirements.txt` only):**
  - `pymupdf: None`, `playwright: None`
  - App import & startup: `GET /: 200`, `GET /health: 200`, `GET /docs: 200`
  - Collection: `collected 105 items / 2 skipped`
  - **`105 passed, 2 skipped, 1 warning in 1.91s`**
    - `SKIPPED [1] tests/test_phase9_real_browser.py:16: could not import 'playwright.async_api': No module named 'playwright'`
    - `SKIPPED [1] tests/test_phase9_real_pdf.py:10: could not import 'pymupdf': No module named 'pymupdf'`

---

## D. Cross-Platform Verification

- **macOS (`27.2.0 arm64`, Python `3.11.14`):** **VERIFIED** (all checks above executed and passed).
- **Windows 10/11:** **PENDING** — no Windows host is accessible from this macOS environment. Do not claim Windows verified until executed on Windows:
  ```powershell
  .\.venv\Scripts\python.exe --version
  .\.venv\Scripts\python.exe -m compileall -q app tests scripts server.py
  .\.venv\Scripts\python.exe -m pip check
  .\.venv\Scripts\python.exe -m pytest -q
  .\.venv\Scripts\python.exe -m pytest tests\test_phase9_1_sqlite_lifecycle.py -v
  .\.venv\Scripts\python.exe -m pytest tests\test_phase9_real_pdf.py -v
  .\.venv\Scripts\python.exe -m pytest tests\test_phase9_real_browser.py -v
  ```

---

## E. API & Security Regression Checks

Live foreground `server.py --host 127.0.0.1 --port 8789` smoke check:

- `GET /` → `200`
- `GET /health` → `200`
- `GET /docs` → `200`
- `POST /inspect` `http://127.0.0.1:8789/health` → `403` (`error.code=blocked`)
- `POST /inspect` `http://169.254.169.254/latest/meta-data/` → `403` (`error.code=blocked`)
- `POST /open` `http://127.0.0.1:8789/` → `403` (`error.code=blocked`)
- `POST /find` (`"Python FastAPI documentation"`, `role="engineering"`) → `200` (`keys=['results']`, `results=10`)
- `POST /inspect` `https://example.com/` → `200` (`keys=['outline', 'warnings']`, `slices=1`)
- `POST /open` `slice_id="overview"` → `200` (`keys=['content', 'date', 'kind', 'slice_id', 'warnings']`, `kind=section`, `content_len=156`)
- SQLite persistence after shutdown/reopen: `data/cache.db` exists, `example_cached=True`, `versions_count=1`
- Official `agent-search/1` contract and response-size caps unchanged; no credentials logged.

---

## F. Benchmark Quota

**ZERO** quota consumed (no `MODE=practice`, no `MODE=final`, no leaderboard submission).

---

## G. Remaining Limitations

1. **Windows runtime verification pending** for these Phase 9.1 fixes (`WinError 32` re-check required on Windows 10/11).
2. **DNS rebinding TOCTOU:** `validate_public_url()` checks DNS resolution prior to connect, but socket IP pinning is not implemented.
3. **Scanned PDF OCR:** Not implemented; emits honest `partial` warning.

---

## H. Final Readiness Decision

**`PASSED WITH KNOWN LIMITATIONS`**

Both confirmed defects (SQLite connection closing + init-path leak, and optional PyMuPDF import in test collection) are permanently fixed and regression-tested on macOS in both optional-dependency configurations. Re-run the PowerShell commands above on Windows 10/11 to confirm `WinError 32` is eliminated there as well.
