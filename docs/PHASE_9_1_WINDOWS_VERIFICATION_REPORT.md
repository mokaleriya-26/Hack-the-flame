# Phase 9.1W — Windows Final Regression Verification Report

## 1. Final Decision

**`BLOCKED — FIXES REQUIRED`**

**Summary:**
- The original **`PermissionError: [WinError 32]`** SQLite file-handle leak **IS FIXED** in `566167f`: every SQLite connection closes explicitly on success, query exceptions, and initialization exceptions, and immediate `shutil.rmtree(tmp_dir)` cleanup succeeds on Windows without sleeps, retries, or forced `gc`.
- The optional `pymupdf` collection crash **IS FIXED** in `566167f`: `pytest.importorskip("pymupdf")` skips cleanly in an isolated core-only venv (`105 tests collected`, `2 skipped`, zero collection errors).
- **HOWEVER, a genuine, reproducible Windows concurrency failure was caught in `tests\test_phase9_1_sqlite_lifecycle.py::test_sqlite_multithreaded_concurrent_access_and_cleanup`**, failing **2 out of 3 runs** (`3 passed, 1 failed` in focused run; `104 passed, 1 failed, 2 skipped` in isolated venv run; `112 passed` intermittently in one full run) with `OperationalError: database is locked` during unsynchronized concurrent `PRAGMA journal_mode=WAL;` initialization on a brand-new database file.

Per verification-only instructions, **no tracked source files were modified**.

---

## 2. Environment Details

| Item | Value |
| --- | --- |
| **Date** | `2026-12-26` |
| **OS** | `Microsoft Windows NT 10.0.26300.0` (`AMD64`; reported by `/health` as `Windows 10 (AMD64)`) |
| **Python (`.venv`)** | `.\.venv\Scripts\python.exe` — `Python 3.11.9`, `pip 24.0`, `sqlite3 3.45.1` |
| **Git branch** | `main` |
| **Git commit** | `566167f` (`phase 9.1`, on top of `ab75c04` `phase 9`, `b5fe7e7` `phase 9`, `1775ff3` `phase 8`) |
| **Initial `git status`** | Clean (`git status --short` empty) |
| **Optional deps in `.venv`** | `pymupdf==1.28.2` (`True`), `playwright==1.66.1` (`True`, Chromium `161.0.8219.4`) |
| **Core deps verified** | `fastapi`, `httpx`, `bs4`, `pytest` (`True`) |
| **`.env` file** | Not present (left untouched; temporary `.env` auto-copied by `run_windows.bat` was removed after smoke check) |
| **Benchmark quota consumed** | **ZERO** (no `MODE=practice`, no `MODE=final`, no leaderboard submission) |

---

## 3. Expected Phase 9.1 Files & Pattern Verification

All 6 expected Phase 9.1 files are present in `566167f`:

- `app/utils/cache.py`: `with closing(self._connect()) as conn, conn:` at lines `82`, `106`, `125`; `conn.close()` on init exception at line `74`.
- `app/utils/page_cache.py`: `with closing(self._connect()) as conn, conn:` at lines `77`, `108`, `129`, `156`; `conn.close()` on init exception at line `68`.
- `app/core/version_tracker.py`: `with closing(self._connect()) as conn, conn:` at lines `196`, `226`, `314`; `conn.close()` on init exception at line `177`.
- `tests/test_phase9_real_pdf.py`: `pymupdf = pytest.importorskip("pymupdf")` at line `10`.
- `tests/test_phase9_1_sqlite_lifecycle.py`: **Present** (`4` tests, zero sleeps/retries/forced `gc`).
- `docs/PHASE_9_1_HARDENING_REPORT.md`: **Present**.

---

## 4. Verification Outputs

### Compilation & Dependency Checks
```text
Python 3.11.9
.\.venv\Scripts\python.exe -m compileall -q app tests scripts server.py  -> COMPILEALL_EXIT=0
.\.venv\Scripts\python.exe -m pip check                                   -> No broken requirements found. (PIPCHECK_EXIT=0)
```

### Focused SQLite Lifecycle Tests (`tests\test_phase9_1_sqlite_lifecycle.py -v`)
**Result: `1 failed, 3 passed, 1 warning in 1.65s`**
```text
test_sqlite_connections_closed_on_success_for_all_stores PASSED                [ 25%]
test_sqlite_connections_closed_on_query_and_init_exceptions PASSED             [ 50%]
test_sqlite_wal_mode_unicode_path_persistence_and_immediate_cleanup PASSED     [ 75%]
test_sqlite_multithreaded_concurrent_access_and_cleanup FAILED                 [100%]

Captured stderr:
WARNING | flame.cache | Search cache write failed (ignoring): OperationalError
WARNING | flame.cache | Search cache write failed (ignoring): OperationalError

AssertionError:
  assert None == {'idx': 0, 'j': 0}   (sc.get('t0-j0'))
  assert None == {'idx': 2, 'j': 0}   (sc.get('t2-j0'))
```

### Independent Root-Cause Reproduction (6-Thread Barrier on New SQLite File)
```text
RACE ERRORS: [(3, 'OperationalError', 'database is locked')]
```
**Root cause:** In `app/utils/cache.py`, `app/utils/page_cache.py`, and `app/core/version_tracker.py`, `_connect()` executes `conn.execute("PRAGMA journal_mode=WAL;")` **before** checking `if not self._initialized:` on **every** connection and **without a `threading.Lock`**. Switching a new DB from default `DELETE` journal mode to `WAL` requires an exclusive schema lock; concurrent threads racing at `j=0` immediately fail with `sqlite3.OperationalError: database is locked`, which `SQLiteSearchCache.set()` silently catches and logs, dropping the write.

**Recommended minimal fix (for a follow-up Phase 9.2 commit):**
1. Add a per-instance (or path-keyed) `threading.Lock` guarding first-time initialization with double-checked locking on `self._initialized`.
2. Move `conn.execute("PRAGMA journal_mode=WAL;")` inside `if not self._initialized:` so it runs once rather than on every `_connect()`.
3. Set `conn.execute("PRAGMA busy_timeout=5000;")` on opened connections.

### `WinError 32` Regression Status
- **FIXED & VERIFIED:** `test_sqlite_wal_mode_unicode_path_persistence_and_immediate_cleanup` passed immediately with zero `PermissionError: [WinError 32]`, and all live-server `TemporaryDirectory` cleanups passed with zero `WinError 32`.

### Full Test Suite WITH Optional Dependencies (`.venv\Scripts\python.exe -m pytest -q`)
```text
112 passed, 1 warning in 51.78s
```
*(Note: `test_sqlite_multithreaded_concurrent_access_and_cleanup` passed intermittently on this single run, after failing on both the focused run above and the isolated-venv run below. Warning: pre-existing `StarletteDeprecationWarning`.)*

### Focused Real PyMuPDF Tests (`tests\test_phase9_real_pdf.py -v`)
```text
5 passed, 1 warning in 0.82s
```

### Focused Real Playwright Browser Tests (`tests\test_phase9_real_browser.py -v`)
```text
2 passed, 1 warning in 28.85s
```

### Isolated Temporary Virtual Environment WITHOUT PyMuPDF or Playwright
Commands executed (temp venv created and removed afterward; main `.venv` untouched):
```powershell
$tv = Join-Path $env:TEMP "flame_phase9_1_nopdf_venv"
python -m venv $tv
& "$tv\Scripts\python.exe" -m pip install -q -r "Hack-the-flame\requirements.txt"
& "$tv\Scripts\python.exe" -m pytest --collect-only -q
& "$tv\Scripts\python.exe" -m pytest -q
```
Output:
- Collection: **`105 tests collected in 0.20s`** (zero collection errors; `test_phase9_real_pdf.py` and `test_phase9_real_browser.py` skipped cleanly).
- Pytest: **`1 failed, 104 passed, 2 skipped, 1 warning in 27.30s`** — exact same intermittent `test_sqlite_multithreaded_concurrent_access_and_cleanup` failure (`WARNING | flame.cache | Search cache write failed (ignoring): OperationalError`, `assert None == {'idx': 2, 'j': 0}`).
- App import & endpoint probe inside isolated venv: `app GET /: 200 /health: 200 /docs: 200`.

### Server Smoke Tests & API Regression
- **`scripts\run_windows.bat`:** `GET /` `200`, `GET /health` `200` (`Windows 10 (AMD64)`), `GET /docs` `200`. No startup exceptions, no SQLite locking errors.
- **`server.py` API regression & persistence probe (synthetic local fixture):**
  - `GET /` → `200`, `GET /health` → `200` (`Windows 10 (AMD64)`, `agent-search/1`), `GET /docs` → `200`
  - SSRF guard: `POST /inspect` on `http://127.0.0.1/secret` → `403` (`error.code=blocked`); `http://169.254.169.254/latest/meta-data/` → `403` (`error.code=blocked`)
  - Synthetic `POST /find` → `POST /inspect` → `POST /open` → `200` (`results=1`, `slices=1`, `slice_id=wknd`, exact table row returned)
  - SQLite persistence after shutdown/restart: `page_cached=True`, `versions_count=1`, restart `/open` from cache → `200`
  - Temp directory cleanup: `TEMPDIR CLEANUP OK (NO WinError 32!)`
- **Browser processes:** Zero orphaned `chrome` / `chrome-headless-shell` processes.

---

## 5. Git Status & Restrictions

- `git status --short`: only `?? docs/PHASE_9_1_WINDOWS_VERIFICATION_REPORT.md` (zero tracked files modified; zero commits or pushes).
- Benchmark scripts untouched; **`MODE=practice` and `MODE=final` were NOT run**.
- **Benchmark quota consumed: ZERO.**

---

## 6. Remaining Limitations

1. **Unsynchronized SQLite WAL initialization race (BLOCKER):** `PRAGMA journal_mode=WAL;` runs on every `_connect()` without a `threading.Lock`, causing intermittent `OperationalError: database is locked` when multiple threads concurrently hit a new database file on Windows.
2. **No `.env` search provider key** configured on this Windows host (live `/find` without `source.search_url` returns `501 unsupported`).
3. **DNS rebinding TOCTOU** and **no OCR on scanned PDFs** (inherited from Phase 9 report).
4. **Non-blocking `StarletteDeprecationWarning`** in pytest output.
5. **Minor tooling note:** Two background `python` processes (`22212`, `26992`) were visible after canceling long-running stdout-buffered tasks in this session (not Chromium processes).
