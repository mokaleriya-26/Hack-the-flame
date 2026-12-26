# Phase 9.2W — Windows Final SQLite Concurrency Verification Report

## 1. Final Decision

**`PASSED WITH KNOWN LIMITATIONS`**

Both Windows SQLite defects identified in Phases 9W and 9.1W are **verified fixed** on Windows 10/11:
- **SQLite handle leak (`PermissionError: [WinError 32]`):** **FIXED & VERIFIED** across all runs and immediate `shutil.rmtree()` cleanups.
- **SQLite WAL initialization race (`OperationalError: database is locked`):** **FIXED & VERIFIED** — **1/1 initial + 5/5 repeated stress-suite runs (`48/48` test executions, `50+` independent brand-new DB barrier stress iterations)**, **116/116 full pytest**, **5/5 cross-process simultaneous init trials**, and all API regression/persistence probes passed with **zero** lock errors, **zero** dropped writes, and **`active_lock_count() == 0`**.

Rated `PASSED WITH KNOWN LIMITATIONS` strictly because no `.env` search provider key is configured locally on this Windows host (and previously documented non-SQLite limitations: DNS rebinding TOCTOU, no OCR on scanned PDFs, isolated no-PyMuPDF venv not re-run since `a245fcb` did not touch optional-dependency tests).

---

## 2. Environment Details

| Item | Value |
| --- | --- |
| **Date** | `2026-12-26` |
| **OS** | `Microsoft Windows NT 10.0.26300.0` (`AMD64`; reported by `/health` as `Windows 10 (AMD64)`) |
| **Python (`.venv`)** | `.\.venv\Scripts\python.exe` — `Python 3.11.9`, `pip 24.0`, `sqlite3 3.45.1` |
| **Git branch** | `main` |
| **Git commit** | `a245fcb` (`phase 9.2`, directly on top of `8d9c850` `phase 9.1`, `566167f` `phase 9.1`) |
| **Initial `git status`** | Clean (`git status --short` empty) |
| **Optional deps in `.venv`** | `pymupdf==1.28.2` (`True`), `playwright==1.66.1` (`True`, Chromium `161.0.8219.4`) |
| **Core deps** | `fastapi`, `httpx`, `bs4`, `pytest` (`True`) |
| **Benchmark quota consumed** | **ZERO** (no `MODE=practice`, no `MODE=final`, no leaderboard submission) |

---

## 3. Confirmed Phase 9.2 Commit (`a245fcb`)

Verified present via `git show --stat a245fcb`:
```text
app/core/version_tracker.py                 |  48 +++----
app/utils/cache.py                          |  29 +++--
app/utils/page_cache.py                     |  50 ++++----
app/utils/sqlite_lock.py                    |  62 +++++++++
docs/PHASE_9_2_SQLITE_CONCURRENCY_REPORT.md | 101 +++++++++++++++
tests/test_phase9_1_sqlite_lifecycle.py     | 190 ++++++++++++++++++++++++++++
```

Reviewed `app/utils/sqlite_lock.py`: ref-counted per-path lock registry keyed by `os.path.normcase(str(Path(db_path).expanduser().resolve()))` (Windows case/separator safe), releasing and deleting entries when refcount hits `0`, with `SQLITE_BUSY_TIMEOUT_MS = 5000`.

---

## 4. Static Checks

```text
.\.venv\Scripts\python.exe -m compileall -q app tests scripts server.py  -> COMPILEALL_EXIT=0
.\.venv\Scripts\python.exe -m pip check                                   -> No broken requirements found. (PIPCHECK_EXIT=0)
```

---

## 5. Focused SQLite Lifecycle Tests & 5× Repeated Stress Suite

### Initial Run (`tests\test_phase9_1_sqlite_lifecycle.py -v`)
**Result: `8 passed, 1 warning in 5.01s`**
```text
test_sqlite_connections_closed_on_success_for_all_stores PASSED                [ 12%]
test_sqlite_connections_closed_on_query_and_init_exceptions PASSED             [ 25%]
test_sqlite_wal_mode_unicode_path_persistence_and_immediate_cleanup PASSED     [ 37%]
test_sqlite_multithreaded_concurrent_access_and_cleanup PASSED                 [ 50%]
test_concurrent_first_init_with_barrier_and_wal_runs_once PASSED               [ 62%]
test_multiple_store_instances_sharing_one_db_path PASSED                       [ 75%]
test_repeated_concurrent_init_stress_10_iterations PASSED                      [ 87%]
test_init_exception_closes_conn_keeps_uninitialized_and_recovers PASSED        [100%]
```

### Five Consecutive Stress-Suite Executions (5 × 8 = 40 test executions; 50+ brand-new DB barrier iterations)
```text
=== STRESS RUN 1/5 === 8 passed, 1 warning in 6.74s
=== STRESS RUN 2/5 === 8 passed, 1 warning in 5.20s
=== STRESS RUN 3/5 === 8 passed, 1 warning in 4.57s
=== STRESS RUN 4/5 === 8 passed, 1 warning in 5.55s
=== STRESS RUN 5/5 === 8 passed, 1 warning in 5.90s
ALL 5 STRESS SUITE RUNS PASSED
```

- Zero `OperationalError: database is locked`
- Zero dropped cache writes; all records readable
- `active_lock_count() == 0` verified by the test assertions
- Zero `PermissionError: [WinError 32]`
- Zero temporary-directory cleanup failures

---

## 6. Full Regression Suite & Focused Optional Tests

- **Full pytest suite (`.\.venv\Scripts\python.exe -m pytest -q`):**
  - **`116 passed, 1 warning in 70.38s (0:01:10)`** (matches macOS baseline `116`, zero unexpected skips)
  - Warning: pre-existing `StarletteDeprecationWarning` (`httpx` with `starlette.testclient`)
- **Focused PyMuPDF (`tests\test_phase9_real_pdf.py -v`):**
  - **`5 passed, 1 warning in 1.04s`**
- **Focused Playwright Chromium (`tests\test_phase9_real_browser.py -v`):**
  - **`2 passed, 1 warning in 21.73s`**
- **Optional-dependency isolated venv (no PyMuPDF/Playwright):** Not re-run in Phase 9.2W; previously verified in Phase 9.1W (`105 tests collected`, `2 skipped`, `GET /`, `/health`, `/docs` all `200`). Phase 9.2 commit `a245fcb` did not modify `tests/test_phase9_real_pdf.py`, `tests/test_phase9_real_browser.py`, `requirements.txt`, or `pyproject.toml`.

---

## 7. Cross-Process Simultaneous Initialization Test (Windows `spawn`)

Controlled test using 2 independent Python processes launched via `multiprocessing` (`spawn` start method on Windows), synchronized with `multiprocessing.Event`, both hitting the same brand-new SQLite database simultaneously for 10 writes each across `SQLiteSearchCache`, `SQLitePageCache`, and `PageVersionTracker` (5 independent trials):

```text
Trial 1: statuses=(ok, ok) missing=(sc=0, pc=0, vt=0) locked_logs=0
Trial 2: statuses=(ok, ok) missing=(sc=0, pc=0, vt=0) locked_logs=0
Trial 3: statuses=(ok, ok) missing=(sc=0, pc=0, vt=0) locked_logs=0
Trial 4: statuses=(ok, ok) missing=(sc=0, pc=0, vt=0) locked_logs=0
Trial 5: statuses=(ok, ok) missing=(sc=0, pc=0, vt=0) locked_logs=0
CROSS_PROCESS_SUMMARY: [(0, 0, 0, 0), (0, 0, 0, 0), (0, 0, 0, 0), (0, 0, 0, 0), (0, 0, 0, 0)]
```

- Both processes initialized successfully in all **5/5 trials**.
- **Zero** `OperationalError: database is locked` warnings logged.
- **Zero** missing records across all 3 stores (300/300 writes persisted and readable).
- Immediate `shutil.rmtree(td)` cleanup passed in all **5/5 trials** (zero `WinError 32`).

*(Note: Under extreme N-process contention, cross-process coordination still relies on SQLite file locking + `PRAGMA busy_timeout=5000;` rather than an OS file lock.)*

---

## 8. Windows API Regression & Persistence Probe

Executed against `server.py` with local synthetic `source.search_url` fixture:
```text
GET /: 200
GET /health: 200 Windows 10 (AMD64) agent-search/1
GET /docs: 200
SSRF private/metadata IP block: PASS (403 blocked)
API /find->/inspect->/open: PASS (results=1, slices=1, slice_id=wknd)
Persistence: page_cached=True, versions=1
Restart /open from cache: PASS
TEMPDIR CLEANUP OK (NO WinError 32!)
```

- Official `agent-search/1` schemas and response-size caps unchanged.
- Both `SQLitePageCache` and `PageVersionTracker` persisted across clean server shutdown and restart.

---

## 9. `WinError 32` Status

**RESOLVED & VERIFIED** across all unit tests, 5× repeated stress runs, 5× cross-process trials, and live server restart probes.

---

## 10. Git Status & Benchmark Quota

- **`git status --short`:** only `?? docs/PHASE_9_2_WINDOWS_VERIFICATION_REPORT.md` (zero tracked files modified, zero commits/pushes, `.env` untouched, all prior reports preserved).
- **Benchmark quota consumed:** **ZERO** (no `MODE=practice`, no `MODE=final`, no leaderboard submission).

---

## 11. Remaining Limitations

1. **No `.env` search provider key** configured on this Windows machine (live `/find` without `source.search_url` returns `501 unsupported`).
2. **Official `MODE=check` via `bash scripts/run-benchmark.sh`** remains unexecuted inside this sandbox (MSYS2 `0xC0000022` in sandbox + no `.env` provider key).
3. **Isolated core-only venv** was not re-run for `a245fcb` (verified in Phase 9.1W; optional-dependency files unchanged in `a245fcb`).
4. **Cross-process extreme contention** (>2 processes racing first init) relies on SQLite file locking + `PRAGMA busy_timeout=5000;` rather than an OS-level lock file.
5. **DNS rebinding TOCTOU** (no socket IP pinning) and **no OCR on scanned PDFs** (unchanged from Phase 9/9.1).
6. **Non-blocking `StarletteDeprecationWarning`** in pytest output.
