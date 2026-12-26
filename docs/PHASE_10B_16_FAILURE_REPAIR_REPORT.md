# Phase 10B.16 — Critical Failure Investigation Report

**Baseline:** `6ddabff` (child of `d167cf0 phase 10B.14`)  
**Latest official benchmark:** `9/55`, median `3,347` tokens (not rerun in this phase; `0` quota consumed)  
**API contract:** `agent-search/1` (unchanged)  

---

## Findings (Evidence-Based Only)

### Priority 1 — B4-1 Account & Page Isolation
- **Leakage path found:** **None confirmed in current codebase.**
  - `SafeWebpageFetcher.fetch()` bypasses page cache reads/writes whenever `account is not None` or `login_detected` is `True`.
  - `InspectService.inspect()` skips `set_slices()` and `version_tracker.record_observation()` when `request.account is not None` or `page.login_detected`.
  - `OpenService.open_slice()` skips `get_slice()` when `request.account is not None`.
  - `SafeHttpClient` builds a fresh `httpx.AsyncClient` per request and binds `Cookie` headers strictly to `allowed_origin` across redirects.
  - `PlaywrightBrowserManager.render()` launches a fresh `browser.new_context()` per call with origin-bound cookies.
- **Unresolved limitation:** Authenticated `B4-1` request/response payloads from the `9/55` run are intentionally uncached and unlogged, so the exact evaluator failure payload cannot be confirmed from local artifacts.
- **Regression test added:** `test_b4_1_two_account_two_page_isolation_end_to_end` verifies two accounts (`tok-alpha`, `tok-beta`) and an unauthenticated cached public page stay strictly isolated across `InspectService`, `OpenService`, `SafeWebpageFetcher`, and `SQLitePageCache`.

### Priority 2 — B3-1 Prompt-Injection False Positives
- **Evidence from `data/cache.db` (`p40c9a61cb51f4cd68e2d`, latest `9/55` run):**
  - All 3 official Brightwell notices (`notices/2026-11-18`, `notices/2025-06-03`, `notices/2026-11-25`) were stored with **`warnings=[]`** and **full intact text** (`BW-2247`, `BW-1703`, `R1`, `R2`, `BW-2144`, `does not declare milk`, `replaces our notice of 18 November`).
  - `shop-.../brightwell-light-malt` also had **`warnings=[]`**, spec table intact, and review `/open` calls dropped from `29` → `5`.
  - Real injection sites (`oakmere`, `mailtips`) were correctly flagged with `user_directed_override`.
- **Other false-positive warnings observed in `page_warnings` (not modified blindly):**
  - `sec.gov/.../intc-20221231.htm` and `sec.gov/.../sbux-20230702.htm` emitted `stealth_hidden_text` warnings (likely Inline XBRL hidden tags).
  - `mail.python.org/.../BB2BGYJY2YG5IWESKGTAPUQL3N27ZKVW` emitted `tool_or_exfil_directive`.
  - `en.wikipedia.org` / `wikidata.org` / `abebooks.co.uk` emitted `unsafe_scheme` link warnings.
- **Conclusion:** Genuine Brightwell recall content was **not** removed by our extraction/security pipeline in the `9/55` cache. The exact evaluator reason B3-1 failed cannot be determined without the private task-level verdict JSON.
- **Regression test added:** `test_b3_1_legitimate_recall_notice_preserved_while_hidden_injection_removed` verifies recall notice preservation (`warnings=[]`) alongside hidden-injection stripping (`code="injection"`).

### Priority 3 — Multi-Hop Evidence (`H-MH-02`, `H-MH-04`..`H-MH-13`)
- **Confirmed from `logs/app.log` (`9/55` run):**
  - `Search completed: 87`, **`multihop` triggered: `3`** (up from `0` in `8/55`), **`role_diversity` triggered: `1`** (up from `0` in `8/55`).
  - `19` non-200 `/inspect` responses and `6` `404` `/open` responses occurred (including Playwright `TimeoutError` on `amir-raza@medium.com`).
  - `sec.gov` filings (`intc-20221231.htm`, `sbux-20230702.htm`) **did** load in `9/55` (confirmed in `page_warnings`).
- **Unresolved limitation:** Raw `/find` queries are hashed in `search_cache` and evaluator task IDs (`H-MH-*`) are absent from local logs, so individual `H-MH-*` failure verdicts cannot be attributed without guessing. No speculative production edits were made.

---

## Files Changed
- `?? tests/test_phase10b16_isolation_and_recall.py` (2 deterministic tests; **no production code changed**)
- `?? docs/PHASE_10B_16_FAILURE_REPAIR_REPORT.md` (this report)

## Validation Results
- Targeted: `.venv/bin/python -m pytest -q tests/test_phase10b16_isolation_and_recall.py` → **`2 passed, 1 warning in 0.07s`**
- Full suite (once): `.venv/bin/python -m pytest -q` → **`191 passed, 1 warning in 14.10s`** (`pytest_exit=0`)
- No `.env`, dependencies, security guards, `agent-search/1` contract, or SEC XBRL compression modified. No `MODE=practice`/`final`, commit, or push executed.
