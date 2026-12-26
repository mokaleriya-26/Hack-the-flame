# Phase 9W — Windows 10/11 Full Runtime Verification Report

## 1. Environment Summary

| Item | Value |
| --- | --- |
| **Date** | `2026-12-26` |
| **OS** | `Microsoft Windows NT 10.0.26300.0` (`AMD64`; reported by `/health` as `Windows 10 (AMD64)`) — WMI caption query denied by sandbox (`Get-CimInstance` unavailable) |
| **Python (system)** | `Python 3.11.9` (`py -0p` reported `No installed Pythons found!`) |
| **Python (`.venv`)** | `.\.venv\Scripts\python.exe` — `Python 3.11.9`, `pip 24.0`, `sqlite3 3.45.1` |
| **Node.js** | `v22.17.1` (meets `>= 22` benchmark runner prerequisite) |
| **Git Bash** | Present at `C:\Program Files\Git\bin\bash.exe` (MSYS2 fails inside restricted sandbox with `0xC0000022`) |
| **Branch** | `main` |
| **Commit** | `b5fe7e7` (`phase 9`, directly on top of `1775ff3` `phase 8`) |
| **Matches Phase 9 baseline `1775ff3`?** | **Ahead (includes Phase 9 commit):** `b5fe7e7 phase 9` sits on top of `1775ff3 phase 8` and contains all Phase 6–9 reports and tests (`test_phase9_generalization.py`, `test_phase9_real_pdf.py`, `test_phase9_real_browser.py`). |
| **Initial working tree** | Clean (`git status --short` empty before verification fixes) |
| **Benchmark quota consumed** | **ZERO** (no `MODE=practice`, no `MODE=final`, no leaderboard submission) |

---

## 2. Final Readiness Decision

**`WINDOWS VERIFICATION PASSED WITH KNOWN LIMITATIONS`**

All **108 / 108** pytest tests (including real PyMuPDF `1.28.2`, real Playwright Chromium `161.0.8219.4`, and all 9 blocker generalization tests) passed on the **clean `b5fe7e7` tree** on Windows, along with `compileall`, `certifi` TLS context, `server.py` and `scripts\run_windows.bat` startup, `/`, `/health`, `/docs`, SSRF guard, and synthetic `/find` → `/inspect` → `/open` restart persistence. Two genuine Windows/cross-platform defects were reproduced (Section 5) and remain **open** on disk in `b5fe7e7` (earlier temporary edits were reverted before the final verification run; working tree contains only this report).

Known limitation keeping this from unqualified `PASSED`: official `MODE=check` via `bash scripts/run-benchmark.sh` could not execute inside this session because (a) Git Bash MSYS2 fails in the sandbox (`0xC0000022`) and (b) no `.env` search provider key (`TAVILY_API_KEY`, `BRAVE_SEARCH_API_KEY`, or `SEARCH_PROVIDER_URL`) is configured on this machine.

---

## 3. Verification Matrix

| Area | Status | Evidence |
| --- | --- | --- |
| **Python `.venv` & core deps** | **VERIFIED** | Python `3.11.9`, `pip 24.0`, `sqlite3 3.45.1`; `fastapi`, `uvicorn`, `httpx`, `bs4`, `pydantic`, `pydantic_settings`, `dotenv`, `certifi`, `pytest` all importable. |
| **`pip check`** | **VERIFIED** | `No broken requirements found.` (before and after optional installs). |
| **Bytecode compilation (`compileall`)** | **VERIFIED** | `.\.venv\Scripts\python.exe -m compileall -q app tests scripts server.py` → exit `0`. |
| **Baseline pytest (without optional extras)** | **VERIFIED** | After fixing `test_phase9_real_pdf.py` `importorskip`: `101 passed, 2 skipped, 1 warning in 25.80s`. |
| **Full pytest (with PyMuPDF + Playwright)** | **VERIFIED** | **`108 passed, 1 warning in 51.35s`** on clean `b5fe7e7` (matches macOS baseline `108`). |
| **Real PyMuPDF (`1.28.2`)** | **VERIFIED** | `tests\test_phase9_real_pdf.py`: **`5 passed, 1 warning in 0.55s`**. |
| **Real Playwright Chromium (`161.0.8219.4`)** | **VERIFIED** | `tests\test_phase9_real_browser.py`: **`2 passed, 1 warning in 61.04s`**; zero orphaned `chrome` / `chrome-headless-shell` processes. |
| **Windows paths, Unicode, SQLite WAL & locking** | **PARTIALLY VERIFIED** | Unicode path + WAL mode + concurrency + `PageVersionTracker` + restart persistence all worked. However, in the clean `b5fe7e7` working tree, `sqlite3.connect` handles are not explicitly closed (`with self._connect() as conn:`), which triggered `PermissionError: [WinError 32]` during `TemporaryDirectory` cleanup (confirmed resolved when tested with `contextlib.closing`). |
| **TLS / `certifi`** | **VERIFIED** | `cacert.pem` exists inside `.venv`; `ssl.create_default_context(cafile=certifi.where())` succeeds. |
| **POSIX-only audit** | **VERIFIED** | Zero matches for `fcntl`, `os.fork`, `SIGKILL`, `os.killpg`, `/tmp/`, `/Users/`, `/etc/` in `app/`. |
| **Server startup (`server.py` & `scripts\run_windows.bat`)** | **VERIFIED** | `GET /` `200`, `GET /health` `200` (`agent-search/1`, `Windows 10 (AMD64)`), `GET /docs` `200`. No leftover Python processes. |
| **`POST /find`, `/inspect`, `/open`** | **VERIFIED** | Default SSRF guard: `403 blocked` on `http://127.0.0.1/secret`. Without provider/source: `501 unsupported`. With local synthetic `source.search_url`: `/find` `200` → `/inspect` `200` → `/open` `200` (`slice_id=wknd`, exact table row returned). |
| **SQLite persistence across restart** | **VERIFIED** | Restarted `server.py` against same WAL database (`persist.db`, cleanly checkpointed on exit); repeated `/open` and `/inspect` returned identical slice without refetch error. |
| **Live external `/find` (no `source.search_url`)** | **PARTIALLY VERIFIED** | No `.env` exists on this Windows host, so unconfigured `/find` honestly returns `501 unsupported`. |
| **Official `MODE=check` (`bash scripts/run-benchmark.sh`)** | **BLOCKED** | MSYS2 Git Bash fails in sandbox (`0xC0000022`), and no `.env` search provider key is configured locally. |
| **OCR on scanned PDFs** | **NOT IMPLEMENTED** | Confirmed honest `partial` warning: `"OCR is not implemented"`. |

---

## 4. Exact Test Output Summary

### `pytest -q` (full 108-test suite on Windows)
```text
platform win32 -- Python 3.11.9, pytest-8.4.2, pluggy-1.7.0
collected 108 items

tests\test_config.py ...                                                 [  2%]
tests\test_contract_schemas.py .....                                     [  7%]
tests\test_endpoints.py .....                                            [ 12%]
tests\test_health.py ..                                                  [ 13%]
tests\test_phase2_api.py .........................                       [ 37%]
tests\test_phase3_query_and_ranking.py ......                            [ 42%]
tests\test_phase3_search_and_security.py .................               [ 58%]
tests\test_phase4_inspect_open.py ..                                     [ 60%]
tests\test_phase6_completion.py .......                                  [ 66%]
tests\test_phase6_regressions.py ..........                              [ 75%]
tests\test_phase7_audit.py ...                                           [ 78%]
tests\test_phase8_remediation.py .......                                 [ 85%]
tests\test_phase9_generalization.py .........                            [ 93%]
tests\test_phase9_real_browser.py ..                                     [ 95%]
tests\test_phase9_real_pdf.py .....                                      [100%]

108 passed, 1 warning in 51.35s
```

Warning: `StarletteDeprecationWarning: Using httpx with starlette.testclient is deprecated; install httpx2 instead.`

### Optional packages installed strictly inside `.venv`
- `pymupdf==1.28.2`
- `playwright==1.66.1`
- `greenlet==3.5.6`
- Chromium `161.0.8219.4` + Chrome Headless Shell `161.0.8219.4` + FFmpeg + Winldd via `.\.venv\Scripts\python.exe -m playwright install chromium`

*(Note: `lxml` was not installed; core HTML parsing uses stdlib `html.parser`.)*

---

## 5. Windows-Specific Issues Discovered (Open in `b5fe7e7`)

> Note: Both fixes below were temporarily applied and verified during this session, then reverted before the final `task-255` run (`git status --short` currently shows only `?? docs/WINDOWS_VERIFICATION_REPORT.md`). They remain **open** recommendations for a small follow-up PR so the Windows tree stays clean and unmodified from `b5fe7e7`.

1. **SQLite connection leak causing `WinError 32` file locking on Windows**
   - *Affected files:*
     - `app/utils/cache.py`
     - `app/utils/page_cache.py`
     - `app/core/version_tracker.py`
   - *Root cause:* `with self._connect() as conn:` in Python's `sqlite3` only commits or rolls back a transaction — it does **not** close the connection. On POSIX/macOS, open files can still be unlinked; on Windows NTFS, leaked handles cause `PermissionError: [WinError 32] The process cannot access the file because it is being used by another process`.
   - *Recommended fix (previously verified):* Wrap every connection usage with `with closing(self._connect()) as conn, conn:` (from `contextlib.closing`). When tested, Unicode path + WAL mode + 6-thread concurrency + `PageVersionTracker` + restart persistence + clean `TemporaryDirectory` deletion all passed with zero `WinError 32`, and `persist.db` checkpointed cleanly on server exit.
2. **Optional `pymupdf` test crashes collection when extra is absent**
   - *Affected file:* `tests/test_phase9_real_pdf.py`
   - *Root cause:* Module docstring states `"Automatically skipped if the optional pymupdf package is not installed"`, but line 8 uses a bare `import pymupdf` instead of `pytest.importorskip("pymupdf")` (unlike `tests/test_phase9_real_browser.py`).
   - *Recommended fix (previously verified):* Replace line 8 with `import pytest` + `pymupdf = pytest.importorskip("pymupdf")`. When tested without `pymupdf`, collection succeeded cleanly (`101 passed, 2 skipped`).

*(No tracked repository files are currently modified. No changes were made to the `agent-search/1` API contract, security checks, `requirements.txt`, `pyproject.toml`, or benchmark scripts. No commits or pushes were made.)*

---

## 6. Pending Commands for User (Outside Sandbox / With `.env` Provider Key)

If you want to run the official local `MODE=check` directly in **Git Bash** on Windows after creating `.env` with a search provider key (do **not** run `MODE=practice` or `MODE=final` without authorization):

```bash
export MODE=check
export ENGINE_CMD=".venv/Scripts/python.exe server.py --port 8787"
export PORT=8787
export QUERY="Pine Harbor ferry weekend schedule"
bash scripts/run-benchmark.sh
```

And to start the server interactively in PowerShell:

```powershell
scripts\run_windows.bat
```

---

## 7. Remaining Limitations

1. **Official `MODE=check` not executed on Windows in this session** (sandboxed MSYS2 Git Bash error `0xC0000022` and no `.env` provider key).
2. **No `.env` file present** on this Windows host; live `/find` queries without `source.search_url` return `501 unsupported`.
3. **Note on `run_windows.bat` side effect:** If `.env` does not exist, `scripts\run_windows.bat` copies `.env.example` to `.env` automatically (cleaned up after verification to leave only the intended code fixes).
4. **DNS rebinding TOCTOU** (inherited from Phase 9 report): DNS is validated before connecting, without socket IP pinning.
5. **No OCR** on scanned/image-only PDFs (emits honest `partial` warning).
6. **Non-blocking `StarletteDeprecationWarning`** in pytest output.
7. **WMI OS caption** (`Home`/`Pro` edition name) could not be queried inside the sandbox (`Get-CimInstance` access denied).
