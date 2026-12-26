# Phase 9.2 — SQLite Concurrency Hardening Report

Date: 2026-12-26
Branch: `main`
Base commit: `8d9c850` (`phase 9.1`, parent `566167f`, `ab75c04`, `b5fe7e7`, `1775ff3`)
Benchmark quota consumed: **ZERO** (no `MODE=practice`, no `MODE=final`, no leaderboard submission)

## Final Decision

**`PASSED WITH KNOWN LIMITATIONS`**

The SQLite WAL initialization race is fixed with a shared, ref-counted, path-keyed lock registry, double-checked initialization, and per-connection `PRAGMA busy_timeout=5000;`. All `116` tests pass on macOS (including an 8-thread × 10-iteration barrier stress test with immediate cleanup). Windows 10/11 re-verification for this commit remains pending on a Windows host.

---

## 1. Exact Root Cause

In `app/utils/cache.py`, `app/utils/page_cache.py`, and `app/core/version_tracker.py`, `_connect()` previously ran `PRAGMA journal_mode=WAL;` **before** checking `if not self._initialized:` on **every** connection without synchronization or `busy_timeout`. Switching a brand-new SQLite database from default `DELETE` journal mode to `WAL` requires an exclusive schema lock; concurrent threads racing at first initialization hit `sqlite3.OperationalError: database is locked`, causing best-effort cache writes to fail silently and reads to return `None` (reproduced in 2/3 focused runs on Windows in Phase 9.1W).

---

## 2. Lock Architecture & Synchronization Boundary

Added [sqlite_lock.py](file:///Users/riyamokale/Documents/Riya/Hack%20the%20flame/Hack-the-flame/app/utils/sqlite_lock.py):

- **Normalized path registry:** `normalize_db_path()` uses `os.path.normcase(str(Path(db_path).expanduser().resolve()))` so Windows case/separator differences and relative/symlink paths map to the same key.
- **Race-free bounded memory:** `_PATH_LOCKS: dict[str, tuple[threading.Lock, int]]` protected by `_REGISTRY_LOCK`. Each `sqlite_init_lock(db_path)` call increments the refcount before acquiring the per-path lock and decrements/deletes the entry in `finally:` once refcount reaches `0` (active registry size returns to `0` at rest; zero unbounded growth).
- **Double-checked initialization in all 3 stores:**
  1. Open connection (`timeout=5.0`).
  2. Immediately set `PRAGMA busy_timeout=5000;`.
  3. Check `if not self._initialized:` — if false, acquire `sqlite_init_lock(self.db_path)`, re-check `if not self._initialized:`, run `PRAGMA journal_mode=WAL;` + schema creation + `conn.commit()`, then set `self._initialized = True`.
  4. On any exception during init, `conn.close()` runs and the exception propagates (never swallowed, never sets `_initialized = True`).
  5. `with closing(self._connect()) as conn, conn:` remains preserved at all 10 call sites.
- **Cross-process boundary:** Python threading locks coordinate threads and multiple store instances **within one process only**. Separate processes rely on SQLite's own file locking combined with `PRAGMA busy_timeout=5000;` and `timeout=5.0`. Cross-process first-init contention was not tested in this phase.
- **Database semantics preserved:** schemas, table names, indexes, cache keys, TTL expiration, serialization, version retention, parameterized SQL, WAL mode, transaction behavior, and public signatures are unchanged.

---

## 3. Files Changed

- **Added:** [sqlite_lock.py](file:///Users/riyamokale/Documents/Riya/Hack%20the%20flame/Hack-the-flame/app/utils/sqlite_lock.py)
- **Modified:**
  - [cache.py](file:///Users/riyamokale/Documents/Riya/Hack%20the%20flame/Hack-the-flame/app/utils/cache.py)
  - [page_cache.py](file:///Users/riyamokale/Documents/Riya/Hack%20the%20flame/Hack-the-flame/app/utils/page_cache.py)
  - [version_tracker.py](file:///Users/riyamokale/Documents/Riya/Hack%20the%20flame/Hack-the-flame/app/core/version_tracker.py)
  - [test_phase9_1_sqlite_lifecycle.py](file:///Users/riyamokale/Documents/Riya/Hack%20the%20flame/Hack-the-flame/tests/test_phase9_1_sqlite_lifecycle.py)
- **Added report:** [PHASE_9_2_SQLITE_CONCURRENCY_REPORT.md](file:///Users/riyamokale/Documents/Riya/Hack%20the%20flame/Hack-the-flame/docs/PHASE_9_2_SQLITE_CONCURRENCY_REPORT.md)
- All prior reports (including `docs/PHASE_9_1_WINDOWS_VERIFICATION_REPORT.md`) preserved untouched; no commits or pushes made.

---

## 4. Regression Tests Added

In [test_phase9_1_sqlite_lifecycle.py](file:///Users/riyamokale/Documents/Riya/Hack%20the%20flame/Hack-the-flame/tests/test_phase9_1_sqlite_lifecycle.py) (retaining all 4 Phase 9.1 tests intact):

- **Test A (`test_concurrent_first_init_with_barrier_and_wal_runs_once`):** 8 barrier-synchronized threads hit a brand-new DB simultaneously; verifies zero errors, every write persisted, WAL active, and `active_lock_count() == 0`.
- **Test B (`test_multiple_store_instances_sharing_one_db_path`):** 2 `SQLiteSearchCache` instances (mixing relative/resolved paths) + `SQLitePageCache` + `PageVersionTracker` initialize concurrently on one DB path via 8-thread barrier; verifies cross-instance visibility and `active_lock_count() == 0`.
- **Test C (`test_repeated_concurrent_init_stress_10_iterations`):** 10 independent brand-new DB iterations × 8 barrier-synchronized threads across all store classes, verifying zero errors, all writes persisted, `active_lock_count() == 0`, and immediate `shutil.rmtree` cleanup.
- **Test D (`test_init_exception_closes_conn_keeps_uninitialized_and_recovers`):** fails first `CREATE TABLE` directly via `_connect()`; verifies exception propagates, connection closes, `_initialized` remains `False`, registry empties, retry succeeds, `WAL` pragma is **not** re-executed on subsequent connections, and immediate cleanup succeeds.

---

## 5. Verification Outputs

### macOS (`27.2.0 arm64`, Python `3.11.14`) — VERIFIED
- `.venv/bin/python -m compileall -q app tests scripts server.py` → **exit code 0**
- `.venv/bin/python -m pip check` → **`No broken requirements found.`**
- `.venv/bin/python -m pytest tests/test_phase9_1_sqlite_lifecycle.py -v` → **`8 passed, 1 warning in 0.42s`**
- `.venv/bin/python -m pytest -q` → **`116 passed, 1 warning in 13.08s`** (`112` baseline + `4` new concurrency tests; warning is pre-existing `StarletteDeprecationWarning`)

### Windows 10/11 — PENDING
No Windows host is accessible from this macOS environment. Run after syncing changes to Windows:

```powershell
.\.venv\Scripts\python.exe -m compileall -q app tests scripts server.py
.\.venv\Scripts\python.exe -m pip check
.\.venv\Scripts\python.exe -m pytest tests\test_phase9_1_sqlite_lifecycle.py -v
.\.venv\Scripts\python.exe -m pytest -q
```

Expected: zero `OperationalError: database is locked`, all writes persisted, zero `WinError 32`, immediate temp-dir cleanup, `116 passed`.

### Local API Regression Check (`127.0.0.1:8790`)
- `GET /` → `200`, `GET /health` → `200`, `GET /docs` → `200`
- SSRF `/inspect` `http://127.0.0.1:8790/health` → `403` (`code=blocked`)
- SSRF `/inspect` `http://169.254.169.254/latest/meta-data/` → `403` (`code=blocked`)
- `POST /find` (`"Python FastAPI documentation"`, `role="engineering"`) → `200` (`results=10`)
- `POST /inspect` `https://example.com/` → `200` (`slices=1`)
- `POST /open` `slice_id="overview"` → `200` (`kind=section`, `content_len=156`)
- Reopened `data/cache.db`: `example_cached=True`, `versions=1`

---

## 6. Benchmark Quota & Remaining Limitations

- **Benchmark quota consumed:** **ZERO**.
- **Remaining limitations:**
  1. Windows 10/11 runtime re-verification of this Phase 9.2 commit is pending.
  2. Cross-process first-init contention relies on SQLite locking + `busy_timeout=5000` (not directly stress-tested across processes).
  3. DNS rebinding TOCTOU (no socket IP pinning) and scanned PDF OCR remain unchanged from Phase 9/9.1.
  4. Optional deps (`pymupdf`, `playwright`) remain optional with `pytest.importorskip` intact.
