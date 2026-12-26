# Phase 10B.14W — Windows Verification Report

**Date:** 2026-12-27 (IST)  
**Branch / Commit:** `main` @ `d167cf06104bc90b8f01ec81c6358db7b6948d24` (`phase 10B.14`)  
**Platform:** `Microsoft Windows NT 10.0.26300.0` (`AMD64`), Python `3.11.9` (`.venv\Scripts\python.exe`)  
**API Contract:** `agent-search/1` (unchanged)  
**Benchmark Quota Consumed:** **0** (`MODE=check` only; no `MODE=practice` or `MODE=final`)

---

## Results

| # | Check | Status | Exact Result |
| --- | --- | --- | --- |
| 1 | Commit & Phase 10B.14 files | **VERIFIED** | `d167cf0 phase 10B.14` (`7 files changed, 419 insertions(+), 35 deletions(-)`), clean working tree before report creation. |
| 2 | `python -m compileall -q app tests` | **VERIFIED** | `COMPILEALL_EXIT=0` |
| 3 | `python -m pip check` | **VERIFIED** | `No broken requirements found.` (`PIP_CHECK_EXIT=0`) |
| 4 | `python -m pytest -q` | **VERIFIED** | **`189 passed, 1 warning in 71.26s (0:01:11)`**, `PYTEST_EXIT=0` *(pre-existing `StarletteDeprecationWarning` in `fastapi/testclient.py`)*. |
| 5 | Phase 10B.13 XBRL tests (`test_phase10b13_xbrl_tables.py`) | **VERIFIED** | **`5/5 passed`** within full suite. |
| 6 | Phase 10B.14 accuracy tests (`test_phase10b14_accuracy.py`) | **VERIFIED** | **`5/5 passed`** within full suite. |
| 7 | Official `MODE=check` (`port=8787`, temp DB) | **VERIFIED** | **`Engine smoke check passed.`** (`MODE_CHECK_EXIT=0`). `/find` `200 OK` (`2,332.95 ms`, `tavily` 20 raw / 20 deduped), `/inspect` `200 OK` (`5,984.41 ms`), `/open` `200 OK` (`18.06 ms`, cache hit). |

---

## Observations & Safety Confirmations

- **Top `/find` result in `MODE=check`:** `https://docs.python.org/uk/3.12/library/asyncio.html` (upgraded from `3.9` to `3.12`, though note the non-English `/uk/` locale path from Tavily).
- **Windows pytest stdout pipe:** `pytest -q` printed its full `189 passed, 1 warning in 71.26s` / `PYTEST_EXIT=0` summary before the harness pipe lingered; the finished task was canceled after capturing output.
- **No code/config/history changes:** Zero edits to production code, tests, `.env`, `.env.example`, or dependencies. No secrets printed. No `MODE=practice` or `MODE=final` executed. Not committed or pushed.

## Verdict

**PHASE 10B.14W WINDOWS VERIFICATION: PASSED**
