# Phase 10B.17 — Runtime Failure Triage Report

**Baseline:** `6ddabff` (Phase 10B.16)  
**Latest benchmark:** `9/55` (not rerun; `0` quota consumed)  
**API contract:** `agent-search/1` (unchanged)  

---

## 1. Triage Findings (`logs/app.log` & `data/cache.db`, `9/55` run)

- **19 non-200 `/inspect` responses:** `10× 404`, `5× 504` (`15.0–16.6 s` timeouts), `2× 502`, `2× 403`. Exact URLs are not logged by the HTTP middleware, so only the 4 Playwright warnings could be attributed directly:
  - `https://dsc.duq.edu/cgi/viewcontent.cgi?article=2092&context=dlr` → Playwright `Error` (×2).
  - `https://amir-raza@medium.com/...` → Playwright `TimeoutError` (×2, `15 s` each).
- **6 non-200 `/open` responses:** all `6× 404` (`1.7–9.0 s`). At least one followed a `Slice cache hit` on `wikidata.org/wiki/Q37064`; exact missing slice IDs/URLs were not logged prior to this phase.
- **3 multi-hop searches:**
  - `01:22:25` `providers=['tavily', 'exa'] raw=50 deduped=30 reason=sufficient+multihop(1)` (`3.4 s`)
  - `01:23:03` `providers=['tavily'] raw=30 deduped=25 reason=sufficient+multihop(1)` (`2.4 s`)
  - `01:24:00` `providers=['tavily'] raw=30 deduped=25 reason=sufficient+multihop(1)` (`2.9 s`)
  - Subqueries returned `10` candidates each and increased deduped pool from `20 → 25/30`, but raw queries/URLs per subquery are not logged locally, so individual source survival cannot be verified from logs alone.
- **10 SEC URLs in `data/cache.db`:**
  - **`0000320193-23-000106.txt` (Apple FY2023 full-submission SGML bundle):** **`4,448` plain-text slices, `0` tables** — confirmed parser defect.
  - `ibm-20231231.htm`: `58` slices, `20` tables, `0` `fin_tables` (summary 10-K wrapper; financial statements live in exhibit).
  - `aapl-20230930.htm` (`11` fin tables), `intc-20221231.htm` (`16` fin tables), `bby-2019x10k.htm` (`6` fin tables), `sbux-20230702.htm` (`5` fin tables), `ibm-20230331x10q.htm` (`14` fin tables) all extracted cleanly (`max_chars <= 3,996`).

---

## 2. Three Confirmed Fixes Applied

1. **`app/core/content_extractor.py`** — In `extract_all()`, detect SEC EDGAR full-submission `.txt` SGML bundles (`<SEC-DOCUMENT>` / `<DOCUMENT>`) and parse the embedded primary `<TEXT><html>...</html>` document through `_extract_html()` instead of splitting raw SGML into thousands of table-less text slices.
2. **`app/core/webpage_fetcher.py`** — Skip Playwright browser fallback for URLs with embedded userinfo (`parsed.username`/`parsed.password`, e.g. `amir-raza@medium.com`) or `viewcontent.cgi` download paths (e.g. `dsc.duq.edu`), avoiding wasted 15s Chromium timeouts and errors.
3. **`app/services/open_service.py`** — Log non-secret `Slice not found | url=... | slice_id=...` on `SliceNotFoundError` so future `/open` `404`s are directly diagnosable.

---

## 3. Validation Results

- **New test file:** `tests/test_phase10b17_runtime_fixes.py` (2 deterministic tests).
- **Targeted:** `2 passed, 1 warning in 0.04s`.
- **`compileall`:** exit `0`.
- **`pip check`:** `No broken requirements found.` (exit `0`).
- **Full `pytest -q` (once):** **`193 passed, 1 warning in 14.16s`** (`pytest_exit=0`).
- **Unchanged:** `agent-search/1` contract, SSRF guards, auth/cookie isolation, SEC XBRL compression, `.env`, dependencies. No `MODE=practice`/`final`, commit, or push executed.

## 4. Unresolved Limitations
- Exact URLs for the remaining non-200 `/inspect` (`404`/`502`/`504`/`403`) and `/open` (`404`) responses from the past `9/55` run are not recoverable from existing logs.
- Multi-hop subquery URL-level survival requires logging subquery candidates/URLs in a future run (not present in `9/55` logs).
