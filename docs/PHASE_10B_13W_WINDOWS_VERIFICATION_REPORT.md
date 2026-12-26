# Phase 10B.13W — Windows Cross-Platform Verification Report

**Project:** Hack the Flame 2.0 — Agent Search Engine  
**Scope:** SEC Inline XBRL Table Compression & Financial Statement Ranking  
**API Contract:** `agent-search/1` (unchanged)  
**Branch / Commit:** `main` @ `16050245a9c2c1f8cfc776bd4d1991d77f99af66` (`phase 10B.13`)  
**macOS Baseline Compared:** `docs/PHASE_10B_13_IMPLEMENTATION_REPORT.md` (macOS Apple Silicon, Python `3.11.14`)  
**Platform Verified:** `Microsoft Windows NT 10.0.26300.0` (`AMD64`), Python `3.11.9` (`.venv\Scripts\python.exe`), Node.js `v22.17.1`  
**Date:** 2026-12-27 (IST)  
**Benchmark Quota Consumed:** **0** (`MODE=check` only; no `MODE=practice` or `MODE=final` executed)

---

## 1. Verification Matrix

| # | Area | Status | Windows Measured Evidence | macOS Comparison |
| --- | --- | --- | --- | --- |
| 1 | Environment & Git baseline (`1605024`) | **VERIFIED** | Branch `main`, commit `16050245a9c2c1f8cfc776bd4d1991d77f99af66` (`phase 10B.13`), OS `Windows NT 10.0.26300.0`, Python `3.11.9`, Node `v22.17.1`. Clean working tree before report creation. | Exact commit pulled from macOS. |
| 2 | Three Phase 10B.13 files present | **VERIFIED** | `git show --stat HEAD` confirms `app/core/content_extractor.py` (`+283/-14`), `docs/PHASE_10B_13_IMPLEMENTATION_REPORT.md` (`+181`), and `tests/test_phase10b13_xbrl_tables.py` (`+302`). | Exact match (`3 files, 766 insertions, 14 deletions`). |
| 3 | `python -m compileall -q app tests` | **VERIFIED** | Exit code **`0`** (`COMPILEALL_EXIT=0`). | Exact match (`compileall_exit=0`). |
| 4 | `pip check` | **VERIFIED** | `No broken requirements found.` Exit code **`0`** (`PIP_CHECK_EXIT=0`). | Exact match (`pip_check_exit=0`). |
| 5 | `pytest -q` (full suite) | **VERIFIED** | **`184 passed, 1 warning in 61.80s (0:01:01)`**, **`PYTEST_EXIT=0`** (including `test_phase10b13_xbrl_tables.py` 5/5, SSRF, auth isolation, direct source isolation, prompt-injection, Playwright, PyMuPDF, and SQLite lifecycle tests). | Exact count match (`184 passed, 1 warning in 14.45s`). |
| 6 | Official local `MODE=check` | **VERIFIED** | `POST /find` `200 OK` (`1,417.97 ms`), `POST /inspect` `200 OK` (`4,875.27 ms`), `POST /open` `200 OK` (`15.02 ms`, slice cache hit). **`Engine smoke check passed.`** Exit code **`0`** (`MODE_CHECK_EXIT=0`). | Exact match (`mode_check_exit=0`, `937.56 / 443.18 / 3.63 ms`). |
| 7 | Apple FY2026 10-K XBRL compression & alignment | **VERIFIED** | `slices=160`, `tables=63`, `total_chars=236,706`, `total_tokens=59,237`, `table_chars=47,432`, `table_tokens=11,882`, `max_chars=3,960` (`≤ 4,000`), `warnings=0`, **`misaligned=0/63`**, `extract_ms=2,388.6`. | **Byte-identical** across every slice/char/token/alignment metric. |
| 8 | Apple FY2026 10-K four required figures | **VERIFIED** | `478,834`, `132,175`, `404,548`, and `145,097` all present in `#1` ranked compact table slices (Section 3). | Exact match (identical slice IDs, token counts, and pipe counts). |
| 9 | Financial statement ranking & TOC demotion | **VERIFIED** | Income, Balance Sheet, and Cash Flow queries all rank numeric statement tables `#1`; explicit Index query ranks Index table `#1`. | Exact match. |
| 10 | `.env` untracked & unchanged; `.env.example` & deps unchanged | **VERIFIED** | `git check-ignore -v .env` confirms `.gitignore:30:.env`; `git ls-files .env` empty; `git diff --stat` on `.env.example`, `requirements.txt`, `pyproject.toml`, and all protected security/service/schema files returned **0 lines**. | Exact match. |
| 11 | No secrets exposed; no production code modified; 0 quota consumed | **VERIFIED** | No `.env` values, API keys, emails, or cookies printed. Zero production/test files modified. Only `MODE=check` executed. | Exact match. |
| 12 | `MODE=practice` / `MODE=final` | **NOT VERIFIED** | Intentionally **not** executed per instructions (0 benchmark quota consumed). | Same. |

---

## 2. Static Checks & Full Test Suite Output

### `compileall` and `pip check`
```text
COMPILEALL_EXIT=0
No broken requirements found.
PIP_CHECK_EXIT=0
```

### `pytest -q`
```text
184 passed, 1 warning in 61.80s (0:01:01)
PYTEST_EXIT=0
```
*(The single warning is the pre-existing `StarletteDeprecationWarning` in `fastapi/testclient.py`.)*

---

## 3. Official Local `MODE=check` Smoke Check

Executed via `C:\Program Files\Git\bin\bash.exe scripts/run-benchmark.sh` on port `8787` with `QUERY="Python asyncio documentation"` and an isolated temporary `CACHE_DB_PATH` (`%TEMP%\phase10b13_check_cache.db`, cleaned up afterward):

```text
2026-12-27T00:57:26+0530 | INFO     | flame | Starting Hack the Flame Agent Search Engine v0.1.0 | contract=agent-search/1 | env=development | bind=127.0.0.1:8787
2026-12-27T00:57:28+0530 | INFO     | flame.search | Search provider=tavily returned 20 raw candidate(s)
2026-12-27T00:57:28+0530 | INFO     | flame.search | Search completed providers=['tavily'] raw=20 deduped=20 reason=sufficient
2026-12-27T00:57:28+0530 | INFO     | flame.http | request_id=f64a88ea97e5 method=POST path=/find status=200 duration_ms=1417.97
2026-12-27T00:57:33+0530 | INFO     | flame.http | request_id=766c009bdb68 method=POST path=/inspect status=200 duration_ms=4875.27
2026-12-27T00:57:33+0530 | INFO     | flame.services.open | Slice cache hit | url=https://docs.python.org/3.9/library/asyncio.html | slice_id=asyncio-asynchronous-i-o
2026-12-27T00:57:33+0530 | INFO     | flame.http | request_id=47d6ab9ed393 method=POST path=/open status=200 duration_ms=15.02
Engine smoke check passed.
MODE_CHECK_EXIT=0
```

- Zero `WARNING` or `ERROR` lines emitted by the server.

---

## 4. Live Apple FY2026 10-K SEC XBRL Regression (`aapl-20260926.htm`)

Fetched directly from `https://www.sec.gov/Archives/edgar/data/320193/000032019326000026/aapl-20260926.htm` (`HTTP 200`, `1,650,123` bytes, `4,434.5 ms`, `text/html`) into an isolated temporary SQLite cache:

### Extraction & Compression Metrics

| Metric | Phase 10B.12W (Before) | Phase 10B.13W (After) | Change | macOS 10B.13 |
| --- | ---: | ---: | ---: | ---: |
| Total slices | `173` | `160` | `-13` (`-7.5%`) | `160` |
| Table slices | `75` | `63` | `-12` (`-16.0%`) | `63` |
| Total document chars | — | `236,706` | — | `236,706` |
| Total document tokens | — | `59,237` | — | `59,237` |
| Total table chars | — | `47,432` | — | `47,432` |
| Total table tokens | — | `11,882` | — | `11,882` |
| Max slice chars (cap `4,000`) | `3,994` | `3,960` | `-34` | `3,960` |
| Warnings | `0` | `0` | `0` | `0` |
| Misaligned tables (inconsistent `\|` count) | — | **`0 / 63`** | — | `0 / 63` |
| Extraction time | `3,491.7 ms` | `2,388.6 ms` | `-31.6%` | — |

### Four Required Figures Preserved

| Required Figure | Status | Slice ID | Tokens | Chars | Pipe Alignment |
| --- | --- | --- | ---: | ---: | --- |
| Total net sales: **`478,834`** | **VERIFIED** | `table-aapl-20260926-table-e2facbfc` | `319` | `1,274` | `pipe_counts=[5]` |
| Net income: **`132,175`** | **VERIFIED** | `table-aapl-20260926-table-e2facbfc` | `319` | `1,274` | `pipe_counts=[5]` |
| Total assets: **`404,548`** | **VERIFIED** | `table-aapl-20260926-table-c1` | `328` | `1,312` | `pipe_counts=[4]` |
| Operating cash flow: **`145,097`** | **VERIFIED** | `table-aapl-20260926-table-c1-7c13ac31` | `531` | `2,121` | `pipe_counts=[5]` |

### Financial Statement Ranking & Response Byte Caps

| Query | Inspect Bytes (`≤ 65,536`) | Open Bytes (`≤ 262,144`) | Top-Ranked `#1` Slice | Warnings |
| --- | ---: | ---: | --- | ---: |
| `consolidated statements of operations total net sales net income` | `2,177` | `1,592` | `table-aapl-20260926-table-e2facbfc` (`table`, `319` tok) | `0` |
| `consolidated balance sheets total assets` | `2,177` | `1,629` | `table-aapl-20260926-table-c1` (`table`, `328` tok) | `0` |
| `consolidated statements of cash flows operating activities` | `1,662` | `2,447` | `table-aapl-20260926-table-c1-7c13ac31` (`table`, `531` tok) | `0` |
| `index to consolidated financial statements` | `1,554` | `927` | `table-aapl-20260926-table-0adfd021` (`table`, `202` tok) | `0` |

---

## 5. Limitations & Platform Notes

- **Windows pytest stdout pipe:** `pytest -q` printed the complete `184 passed, 1 warning in 61.80s (0:01:01)` and `PYTEST_EXIT=0` summary before the harness stdout pipe remained open; the completed background task was canceled after capturing the full output.
- **Sandbox networking & MSYS2:** Live SEC API and Git Bash `MODE=check` required `BypassSandbox: true`; local loopback/offline `pytest`, `compileall`, and `pip check` ran cleanly inside the sandbox with proxy env vars cleared.
- **No cross-platform defects found:** Zero Windows-specific bugs were encountered, so no production code or test changes were made.
- **Benchmark modes not run:** `MODE=practice` and `MODE=final` remain intentionally unexecuted (0 quota consumed).

---

## 6. Final Verdict

**PHASE 10B.13W WINDOWS VERIFICATION: VERIFIED (PASSED)**  
Exact parity with macOS Phase 10B.13 (`16050245a9c2c1f8cfc776bd4d1991d77f99af66`): `compileall=0`, `pip check=0`, `184 passed, 1 warning` (`PYTEST_EXIT=0`), `MODE=check` (`Engine smoke check passed.`, `MODE_CHECK_EXIT=0`), byte-identical Apple FY2026 10-K compression & alignment (`0/63` misaligned, all 4 figures `#1`), and zero unintended changes.
