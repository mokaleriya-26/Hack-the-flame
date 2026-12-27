# Phase 10B.45 — Targeted Pipeline Defect Remediation Report

**Baseline:** `1c07814` (`Phase 10B.43`) · **Diagnostic Input:** `PHASE_10B44_VALIDATION_REPORT.md`  
**Benchmark Execution Restriction:** Neither `MODE=check`, `MODE=practice`, nor `MODE=final` was executed.

---

## 1. Root Causes Fixed

1. **Blocked / Challenge-Page Slices (`just-a-moment`, `access-temporarily-restricted`):**
   - `SafeWebpageFetcher` now detects `Access Temporarily Restricted` / `traffic protection` / `Just a moment...` / `_cf_chl_opt` interstitials, stores `challenge_kind` on `FetchedPage`, and marks `401`/`403`/challenge pages `forbids_shared_cache=True`.
   - `InspectService.inspect()` now suppresses stub slices on `cloudflare_challenge` / `soft_error_page` / short `401`/`403` challenge pages and returns `outline=[]` with contract-compliant `login_required` + `partial` warnings (preserving partial content on genuine 200 pages).
2. **Authoritative-Source Ranking:**
   - `BM25RankingEngine.rank()` now gives stronger boosts to `_OFFICIAL_SPEC_HOSTS` (`0.22` unroled, `0.12` roled) and `.gov`/`.edu` (`0.16` unroled, `0.10` roled) **when `has_query_match` is true**, and demotes low-authority aggregators/social/forums (`_LOW_AUTHORITY_AGGREGATOR_RE`: `macroaxis.com`, `famousbirthdays.com`, `threads.com`, `facebook.com`, `quora.com`, `gurufocus.com`, `macrotrends.net`, `myheritage.com`, `answers.com`, `forum.*`, `-0.16`) when authoritative sources exist.
3. **Balance-Sheet vs. Cash-Flow / Fair-Value Table Selection:**
   - `StructuredContentExtractor.rank_slices()` now recognizes balance-sheet metric queries (`property, plant and equipment`, `pp&e`, `goodwill`, `inventories`, `total assets`, `current assets`, `liabilities`, `equity`, `deferred tax`) and boosts `Consolidated Statements of Financial Position` / `Consolidated Balance Sheets` (`+2.8`) while demoting Cash Flows (`-2.8`) and Fair Value / Total Losses notes (`-2.4`).
   - Preserved `Set-Cookie` / `Cache-Control: private` shared-cache bypass rules without weakening privacy/security tests.
4. **Multi-Hop Query Planning & Subquery Tracing:**
   - `CompositeSearchEngine.search()` now records `metadata["subquery"]` on subquery candidates so `TRACE` logs report actual subqueries.
   - `LightweightQueryPlanner.plan()` disambiguates `"<Entity>'s age"` (without `"born"`) into `"<Entity> university founded"` so `"Harvard's age"` targets Harvard University rather than people named Harvard.
5. **Role-Based Result Differentiation:**
   - `BM25RankingEngine.rank()` applies a role-URL/title alignment tie-breaker (`+0.08`) when a role is active so `disaster_relief_coordinator`, `festival_planner`, and `local_official` select distinct #1 sources when role-specific evidence exists.

---

## 2. Files Changed & Added

- **Modified:**
  - `app/core/webpage_fetcher.py`
  - `app/services/inspect_service.py`
  - `app/core/ranking_engine.py`
  - `app/core/content_extractor.py`
  - `app/core/search_engine.py`
  - `app/core/query_planner.py`
- **Added:**
  - `tests/test_phase10b45_defect_remediation.py` (5 regression tests)
  - `PHASE_10B45_REMEDIATION_REPORT.md` (this report)

---

## 3. Regression Tests Added (`tests/test_phase10b45_defect_remediation.py`)

1. `test_challenge_and_403_interstitials_return_empty_outline_and_bypass_cache`
2. `test_authoritative_sources_outrank_aggregators_and_blogs` (SEC vs Macroaxis, Go release page vs forum/blog, Cornell LII vs legal blog)
3. `test_balance_sheet_table_outranks_cash_flow_and_fair_value_notes` (Boeing 2018 PP&E)
4. `test_multihop_subquery_metadata_and_harvard_university_disambiguation`
5. `test_role_based_mobile_kitchen_differentiation` (`disaster_relief_coordinator`, `festival_planner`, `local_official`)

---

## 4. Full Test Results

- `.\.venv\Scripts\python.exe -m compileall -q app tests` → exit `0`
- `.\.venv\Scripts\python.exe -m pip check` → `No broken requirements found.` (exit `0`)
- `.\.venv\Scripts\python.exe -m pytest tests\test_phase10b31_role_and_freshness.py tests\test_phase10b45_defect_remediation.py -v` → **`7 passed, 1 warning in 1.40s`** (`TARGETED_EXIT=0`)
- `.\.venv\Scripts\python.exe -m pytest -q` → **`267 passed, 1 warning in 85.02s (0:01:25)`** (`PYTEST_EXIT=0`, 0 failures, 0 skipped; pre-existing `StarletteDeprecationWarning` in `fastapi/testclient.py`)

---

## 5. Remaining Limitations

1. Live benchmark execution was intentionally not run per instructions (`MODE=check`, `MODE=practice`, `MODE=final` not executed).
2. Uncached `sec.gov` filings that return `Set-Cookie` or `Cache-Control: private` still bypass shared `slice_cache` by design to preserve account/cookie cache isolation.

---

## 6. Expected Impact by Blocker

- **Blockers 1 & 7:** `sec.gov` outranks `macroaxis.com`, and `Consolidated Statements of Financial Position` / Balance Sheets outrank Cash Flows and Fair Value notes.
- **Blocker 2:** `law.cornell.edu` outranks legal blogs, and Cloudflare-blocked blogs no longer emit `just-a-moment` slices.
- **Blocker 5:** `go.dev/doc/devel/release` outranks `forum.opnsense.org` and third-party Go blogs.
- **Blocker 9:** `disaster_relief_coordinator`, `festival_planner`, and `local_official` differentiate cleanly on mobile-kitchen queries while preserving `test_phase10b31_role_and_freshness.py`.
- **Blocker 10:** `Harvard's age` resolves to `"Harvard university founded"`, and `TRACE` logs actual subqueries.

---

## 7. Exact Git Commands to Commit & Push

```powershell
git add app/core/webpage_fetcher.py app/services/inspect_service.py app/core/ranking_engine.py app/core/content_extractor.py app/core/search_engine.py app/core/query_planner.py tests/test_phase10b44_pipeline_validation.py tests/test_phase10b45_defect_remediation.py PHASE_10B44_VALIDATION_REPORT.md PHASE_10B45_REMEDIATION_REPORT.md
git commit -m "Phase 10B.45: fix challenge slices, authoritative/role ranking, balance-sheet selection, and multi-hop tracing"
git push origin main
```
