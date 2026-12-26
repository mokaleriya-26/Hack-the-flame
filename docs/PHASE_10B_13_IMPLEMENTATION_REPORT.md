# Phase 10B.13 Implementation & Verification Report

**Project:** Hack the Flame 2.0 — Agent Search Engine  
**Scope:** SEC Inline XBRL Table Compression & Financial Statement Ranking  
**API Contract:** `agent-search/1` (unchanged)  
**Platform Verified:** macOS (Apple Silicon), Python `3.11.14`  
**Date:** 2026-12-27  

> [!IMPORTANT]
> **macOS validation is COMPLETE.** Only `tests/test_phase10b13_xbrl_tables.py` was updated to fix the synthetic fixture's missing `<h2>` headings; production code (`app/core/content_extractor.py`) was not modified further. All checks passed with exit code `0`.

---

## 1. Status Summary

| Area | Status | Evidence |
| --- | --- | --- |
| Phase 10B.13 code implementation (`app/core/content_extractor.py`) | **VERIFIED** | Present in working tree (`+283 / -14` lines vs `HEAD`) |
| Inline XBRL colspan & spacer-column compression | **VERIFIED** | Measured on live Apple FY2026 10-K (`37,277` → `11,882` table tokens, **-68.1%**) |
| Financial statement TOC demotion & ranking (live 10-K) | **VERIFIED** | All 3 queries rank numeric statement tables `#1`; explicit index query ranks Index `#1` |
| Apple FY2026 10-K four key figures preserved | **VERIFIED** | `Total net sales` (`478,834`), `Net income` (`$132,175`), `Total assets` (`$404,548`), and operating cash flow table (`145,097`) all verified |
| Protected files / `.env` / dependencies / security controls | **VERIFIED** | Zero diff lines across all protected files; `.env` untracked; no secrets printed |
| `compileall` syntax check (`app tests`) | **VERIFIED** | `compileall_exit=0` |
| `pip check` dependency integrity | **VERIFIED** | `No broken requirements found.` (`pip_check_exit=0`) |
| Full `pytest` suite (`184` tests) | **VERIFIED** | **`184 passed, 1 warning in 14.45s`** (`pytest_exit=0`) |
| Official local `MODE=check` smoke check | **VERIFIED** | `Engine smoke check passed.` (`POST /find`, `/inspect`, `/open` all `200 OK`; `mode_check_exit=0`) |
| Temporary 10-K fixture cleanup (`/tmp/aapl_10k_10b13_verify.htm`) | **VERIFIED** | Removed (`temp_fixture_removed=true`) |
| Windows 10/11 verification | **NOT VERIFIED** | Not executed on Windows in this session |
| Official `MODE=practice` / `MODE=final` benchmark | **NOT VERIFIED** | Intentionally **not** executed (0 benchmark quota consumed) |

---

## 2. Git State & Changed Files

- **Branch:** `main`
- **HEAD Commit:** `7c77003` (`phase 10b12`, tracking `origin/main`)
- **Recent commits:**
  - `7c77003 phase 10b12`
  - `bef2705 phase 10B.12`
  - `8d83235 phase10b`
- **Working tree (`git status --short`):**
  - `M  app/core/content_extractor.py` — `297` lines changed (`+283 insertions, -14 deletions`)
  - `?? tests/test_phase10b13_xbrl_tables.py` — new regression test file (5 tests, all passing)
  - `?? docs/PHASE_10B_13_IMPLEMENTATION_REPORT.md` — this report

### Exact Code Changes in `app/core/content_extractor.py`

1. **Regex constants added:**
   - `_FIN_TOC_TABLE_RE` — matches `index to (consolidated) financial statements` / `table of contents`.
   - `_FIN_NUMERIC_AMOUNT_RE` — detects currency/comma-formatted financial amounts.
   - `_CURRENCY_SYMBOL_ONLY_RE`, `_PCT_OR_CLOSE_ONLY_RE`, `_OPEN_PAREN_ONLY_RE` — detect standalone symbol spacer cells.
2. **Span-tracking grid expansion:**
   - Added `_expand_tr_list_to_grid_with_spans(tr_tags, table)` returning `(grid, span_grid)` where adjacent cells share the same integer `span_id` **if and only if** they came from the same HTML cell's `colspan`.
   - Kept `_expand_tr_list_to_grid(tr_tags, table)` signature intact as a wrapper.
3. **Lossless table compression (`_compress_table_grid`):**
   - Helpers: `_is_blank_or_currency_or_punct`, `_is_prefix_symbol`, `_is_suffix_symbol`, `_can_merge_col_pair_forward`, `_can_merge_col_pair_backward`.
   - **Step 1:** Drops completely empty spacer columns across all rows.
   - **Step 2:** Fixed-point iterative merge of pure `colspan` column pairs and standalone prefix (`$`, `€`, `£`, `¥`, `(`, `[`) / suffix (`%`, `)`, `]`) spacer columns into adjacent numeric columns. Preserves real multi-subcolumn headers (e.g., `Revenue` spanning distinct `Q1` / `Q2`) and unrelated sparse columns.
   - **Step 3:** Deduplicates strictly identical adjacent columns in multi-row tables (or matching `span_id`), protecting distinct equal values in single-row tables.
   - **Step 4:** Within non-header rows only (`r_idx >= header_row_count`), blanks consecutive duplicate non-numeric text labels (`len >= 3`, no digits) while preserving column count and alignment.
   - Wired into `_extract_table_chunks()` with `raw_header_row_count` computed from `thead` before compression.
4. **Financial statement ranking (`StructuredContentExtractor.rank_slices`):**
   - Under `if wants_fin_stmt and not wants_acct_policy:`:
     - Demotes `Index to Consolidated Financial Statements` / `table of contents` / page-only non-numeric tables by **`-4.0`** (unless the query explicitly mentions `"index"`, `"table of contents"`, or `"contents"`).
     - Boosts numeric financial tables matching statement headings by **`+2.4`**.
     - Boosts numeric tables containing key financial line items (`total net sales`, `total revenue`, `net income`, `total assets`, `total liabilities`, `operating activities`, `shareholders'/stockholders' equity`, `gross margin`, `operating income`) by **`+1.6`**.
     - Keeps Note 1 accounting policy tables demoted by **`-1.4`**.

### New Test File: `tests/test_phase10b13_xbrl_tables.py`

Contains 5 deterministic unit tests:
1. `test_inline_xbrl_operations_and_percent_change_compression` — **PASS**
2. `test_preserves_distinct_equal_numbers_sparse_columns_and_subcolumn_headers` — **PASS**
3. `test_chunked_xbrl_table_repeats_headers_and_respects_size_cap` — **PASS**
4. `test_financial_statement_ranking_demotes_toc_and_note1_but_honors_explicit_index_query` — **PASS** (explicit `<h2>` headings added before the three statement tables plus a Note 1 policy table; no assertions weakened)
5. `test_banner_row_colspan_label_deduplication_and_negative_values` — **PASS**

---

## 3. Protected Files, Secrets & Security Check

- **Protected file diff (`git diff -- .env.example requirements.txt pyproject.toml app/core/security_filter.py app/utils/safe_http.py app/core/browser_manager.py app/utils/page_cache.py app/core/search_engine.py app/services/find_service.py app/services/inspect_service.py app/services/open_service.py app/schemas/`):** `0` lines changed (**VERIFIED**).
- **`.env` tracking (`git ls-files .env`):** empty (untracked, **VERIFIED**).
- **Secrets exposure:** No API keys, contact emails, cookies, or `.env` values were displayed or logged (**VERIFIED**).
- **Dependencies:** `requirements.txt` and `pyproject.toml` unchanged; `pip check` reports `No broken requirements found.` (**VERIFIED**).
- **API contract:** `agent-search/1` schemas, routes, SSRF checks, authentication/cookie isolation, `direct_search_url` isolation, and prompt-injection protections were untouched (**VERIFIED**).

---

## 4. Live Apple FY2026 10-K Verification (`aapl-20260926.htm`)

Evaluated directly against the downloaded Apple FY2026 Form 10-K (`/tmp/aapl_10k_10b13_verify.htm`, `1,650,123` bytes, `https://www.sec.gov/Archives/edgar/data/320193/000032019326000026/aapl-20260926.htm`; file removed after validation). Baseline **BEFORE** metrics were measured by executing `git show HEAD:app/core/content_extractor.py` read-only in memory.

### Before vs After Size & Token Measurements

| Metric | BEFORE (`HEAD` `7c77003`) | AFTER (Phase 10B.13) | Change |
| --- | ---: | ---: | ---: |
| Total slices | `173` | `160` | `-13` (`-7.5%`) |
| Table slices | `75` | `63` | `-12` (`-16.0%`) |
| Total document chars | `339,414` | `236,706` | `-102,708` (`-30.3%`) |
| Total document tokens | `84,919` | `59,237` | `-25,682` (`-30.2%`) |
| Total table chars | `148,994` | `47,432` | `-101,562` (`-68.2%`) |
| Total table tokens | `37,277` | `11,882` | `-25,395` (`-68.1%`) |
| Max slice chars (cap `4,000`) | `3,994` | `3,960` | `-34` |
| Warnings | `0` | `0` | `0` |
| Misaligned tables (inconsistent `|` count) | not separately measured | **`0` / `63`** | Uniform alignment verified |

*(Note: A residual `6` lone `$ | digit` and `4` lone `digit | %` patterns remained across the 63 tables due to conservative mixed-column safety guards.)*

### Before vs After Top-3 Ranking Comparison

| Query | BEFORE Top 3 (`HEAD`) | AFTER Top 3 (Phase 10B.13) |
| --- | --- | --- |
| `consolidated statements of operations total net sales net income` | 1. `table-aapl-20260926-table-8a9a6a59` (`956` tok)<br>2. `table-7e893007` *(Index)* (`619` tok)<br>3. `table-7e893007-2` *(Index)* (`620` tok) | 1. `table-aapl-20260926-table-e2facbfc` (`319` tok, **-66.6%**)<br>2. `table-b293049a` (`118` tok)<br>3. `table-d02fc36d` (`66` tok) |
| `consolidated balance sheets total assets` | 1. `table-7e893007` *(Index)* (`619` tok)<br>2. `table-7e893007-2` *(Index)* (`620` tok)<br>3. `overview-part-75` (`523` tok) | 1. `table-aapl-20260926-table-c1` (`328` tok)<br>2. `overview-part-75` (`523` tok)<br>3. `overview-part-76` (`439` tok) |
| `consolidated statements of cash flows operating activities` | 1. `table-7e893007` *(Index)* (`619` tok)<br>2. `table-7e893007-2` *(Index)* (`620` tok)<br>3. `overview-part-80` (`541` tok) | 1. `table-aapl-20260926-table-c1-7c13ac31` (`531` tok)<br>2. `overview-part-80` (`541` tok)<br>3. `overview-part-90` (`419` tok) |
| `index to consolidated financial statements` | *(not queried in baseline script)* | 1. `table-aapl-20260926-table-0adfd021` (`202` tok, **-67.4%** vs `619`)<br>2. `table-0adfd021-2` (`202` tok)<br>3. `table-7521b919-3` (`142` tok) |

### Verification of the Four Required Apple FY2026 Figures

| Required Figure | Status | Verified Values & Top Slice |
| --- | --- | --- |
| Total net sales: `$478,834` | **VERIFIED** | `478,834` (FY2026), `416,161` (FY2025), `391,035` (FY2024) in `table-aapl-20260926-table-e2facbfc` (`319` tok, `27` rows, uniform `pipe_counts={5}`); also `$478,834` / `$416,161` / `15%` in segment table `table-aapl-20260926-table-c13cfe67` (`107` tok) |
| Net income: `$132,175` | **VERIFIED** | `$132,175` (FY2026), `$112,010` (FY2025), `$93,736` (FY2024) plus `Basic $9.01` / `Diluted $8.98` and `( 321 )` in `table-aapl-20260926-table-e2facbfc` |
| Total assets: `$404,548` | **VERIFIED** | `$404,548` (Sep 26, 2026) and `$359,241` (Sep 27, 2025) in `table-aapl-20260926-table-c1` (`328` tok, `32` rows, uniform `pipe_counts={4}`); matching `Total liabilities and shareholders’ equity` in `table-aapl-20260926-table-c2` (`135` tok) |
| Operating cash flow table | **VERIFIED** | `table-aapl-20260926-table-c1-7c13ac31` (`531` tok, `32` rows, uniform `pipe_counts={5}`) containing `Cash generated by operating activities`: `145,097` (FY2026), `111,482` (FY2025), `118,254` (FY2024) plus `( 3,994 )` |

---

## 5. Final macOS Validation Results

### Fix Applied (Test Fixture Only)
In `tests/test_phase10b13_xbrl_tables.py`:
- Added explicit `<h2>Consolidated Statements of Operations</h2>`, `<h2>Consolidated Balance Sheets</h2>`, and `<h2>Consolidated Statements of Cash Flows</h2>` headings before their respective tables so they receive their own titles instead of inheriting the `Note 1` heading.
- Added a Note 1 accounting-policy summary table under `<h2>Note 1 – Summary of Significant Accounting Policies</h2>` and asserted each statement table has its own title and excludes `"Note 1"`.
- No assertions were weakened or removed; production code was untouched.

### `compileall` — **VERIFIED (PASS, exit `0`)**
```text
.venv/bin/python -m compileall -q app tests
compileall_exit=0
```

### `pip check` — **VERIFIED (PASS, exit `0`)**
```text
No broken requirements found.
pip_check_exit=0
```

### `pytest -q` — **VERIFIED (PASS, exit `0`)**
```text
184 passed, 1 warning in 14.45s
pytest_exit=0
```
*(The 1 warning is the pre-existing `StarletteDeprecationWarning` from `fastapi/testclient.py`.)*

### Official Local `MODE=check` — **VERIFIED (PASS, exit `0`)**
Executed via `benchmarks/run-benchmark.sh` on `http://127.0.0.1:8787` with isolated temp `DATA_DIR`, `LOG_DIR`, and `CACHE_DB_PATH` (`QUERY="Python asyncio documentation"`):

```text
2026-12-27T00:44:08+0530 | INFO     | flame | Starting Hack the Flame Agent Search Engine v0.1.0 | contract=agent-search/1 | env=development | bind=127.0.0.1:8787
2026-12-27T00:44:09+0530 | INFO     | flame.search | Search provider=tavily returned 20 raw candidate(s)
2026-12-27T00:44:09+0530 | INFO     | flame.search | Search completed providers=['tavily'] raw=20 deduped=20 reason=sufficient
2026-12-27T00:44:09+0530 | INFO     | flame.http | request_id=74665c8af2b1 method=POST path=/find status=200 duration_ms=937.56
2026-12-27T00:44:10+0530 | INFO     | flame.http | request_id=29bbaabf0f8a method=POST path=/inspect status=200 duration_ms=443.18
2026-12-27T00:44:10+0530 | INFO     | flame.services.open | Slice cache hit | url=https://docs.python.org/3.9/library/asyncio.html | slice_id=asyncio-asynchronous-i-o
2026-12-27T00:44:10+0530 | INFO     | flame.http | request_id=260dc917ab0c method=POST path=/open status=200 duration_ms=3.63
Engine smoke check passed.
INFO:     Finished server process [38935]
mode_check_exit=0
```

- Zero `WARNING` or `ERROR` lines in server output.
- Temporary fixture `/tmp/aapl_10k_10b13_verify.htm` deleted (`temp_fixture_removed=true`).

---

## 6. Remaining Items

1. **Run Phase 10B.13 verification on Windows 10/11** (`compileall`, `pip check`, `pytest -q`, and `MODE=check`) — **NOT VERIFIED** yet.
2. **Do not run `MODE=practice` or `MODE=final`** until explicitly approved (0 benchmark quota consumed).
