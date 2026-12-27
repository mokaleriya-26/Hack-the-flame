# Benchmark Failure Analysis & Remediation Report

**Practice Run ID:** `6b251e5d-8926-4001-b1b1-ea834fef9e72`  
**Baseline Score:** `9 / 55` · **Median Tokens:** `2,955`  
**Artifacts Audited:** `logs/benchmark-2026-12-27T02-28-24-127Z.run.json`, `logs/app.log`, `data/cache.db` (read-only)  
**Benchmark Execution Restriction:** Neither `MODE=check` nor `MODE=final` (nor `MODE=practice`) was executed in this session.

---

## 1. Root Cause Analysis by Failure Category

### Overall Grading Breakdown (`55` tasks)
- **PASS:** `9`
- **`missing_fact`:** `36`
- **`wrong_value`:** `5` (`A1-16`, `A1-18`, `A7-08`, `A7-12`, `A7-13`)
- **`too_much_text`:** `2` (`A1-20`, `A1-21`)
- **`wrong_text`:** `1` (`B4-1`)
- **`wrong_order`:** `1` (`B9-1`)
- **`wrong_source`:** `1` (`H-MH-04`)

### Root Causes Observed in Runtime Logs & Cached Responses

1. **`/open` `404 Slice not found` (`5`×) and `504` / `ConnectTimeout` (`8`× `504`, `2`× `502`)**
   - **Evidence:** All 5 `/open` `404` URLs (`supreme.justia.com`, `roic.ai`, `britannica.com`, `publicnow.com`, `geneastar.org`) had `0` rows in both `page_cache` and `slice_cache`, and `/open` spent `7.47s–29.03s` re-fetching from scratch before failing with `Browser fallback failed: TimeoutError` or `Slice not found`.
   - **Cause:**
     - `SafeWebpageFetcher.fetch()` bundled `not extra_pages` into `is_cacheable`, and `InspectService.inspect()` gated `slice_cache.set_slices()` on `page_cacheable`, so public paginated pages were never cached in `slice_cache` and `/open` had to re-fetch up to 5 pages.
     - `SafeHttpClient.get()` had no bounded retry for transient `ConnectTimeout`, `ConnectError`, `RemoteProtocolError`, or `502`/`503`/`504`.
     - Static HTTP (`15s`) + Playwright fallback (`15s`) + pagination (`15s`) exceeded the benchmark client's `20s` per-call deadline.

2. **Wrong SEC Filing Type (`10-Q` vs `10-K`) & Fiscal Year Mismatches (`A1-07`, `A1-11`, `A1-12`, `A1-16`, `A1-17`, `A7-08`, `A7-12`)**
   - **Evidence:** `data/cache.db` recorded `q223-10q.pdf` (Q2 10-Q) for Starbucks FY2023 10-K (`A7-08`), `annual-report-2023-form-10q-363045` and `ar03/item_eight.htm` (FY2003!) for Microsoft FY2023 (`A1-16`, `A7-12`), and `roic.ai` Cloudflare challenge (`just-a-moment`) for Intel.
   - **Cause:** `BM25RankingEngine.rank()` checked 4-digit years only, had no penalty for `10-Q` / quarterly filings when the query asked for `10-K` / annual report, and did not penalize 2-digit fiscal year mismatches (`ar03`, `q223`).

3. **Third-Party Blog Mirrors Outranking Official Standards & Documentation (`A1-24`, `A1-25`, `A1-26`, `A5-*`)**
   - **Evidence:** `data/cache.db` recorded `.github.io` blogs (`jonludlam.github.io`, `highlevellogic.github.io`, `naimurhasan.github.io`) for HTTP/2 and HTTP caching specs instead of `rfc-editor.org` / `httpwg.org`.
   - **Cause:** `_official_domain_match_boost()` only matched brand tokens from the query against the domain label, giving zero canonical boost to `rfc-editor.org`, `datatracker.ietf.org`, `sec.gov`, `postgresql.org`, `sqlite.org`, `go.dev`, `ruby-lang.org`, or `djangoproject.com` when the domain name didn't literally match a query token.

4. **Multi-Row Table Headers Missing When `<thead>` Is Absent (`A1-18`, `A1-20`, `A1-21`, `A7-13`)**
   - **Cause:** `_extract_table_chunks()` defaulted `raw_header_row_count = 1` whenever `<thead>` was absent, even when Wikipedia/census/medal tables used 2–3 leading `<th>`-only rows (`rowspan`/`colspan` subheaders).

5. **Multi-Hop Query Planner Skipping Entity-Pair & `From X to Y` Questions (`H-MH-02..13`: `0/9`)**
   - **Evidence:** `logs/app.log` showed `multihop(1)` triggered on only `3` of `9` `H-MH-*` tasks.
   - **Cause:** `LightweightQueryPlanner.plan()` required `;`, `"as well as"`, or `>= 2` capitalized entities before splitting `"and"` clauses, and did not split `"From X to Y"` relational queries.

---

## 2. Affected Modules and Functions

- `app/utils/safe_http.py` — `SafeHttpClient.__init__()`, `SafeHttpClient.get()`
- `app/core/webpage_fetcher.py` — `FetchedPage`, `SafeWebpageFetcher.fetch()`
- `app/services/inspect_service.py` — `InspectService.inspect()`
- `app/core/ranking_engine.py` — `_official_domain_match_boost()`, `_is_official_spec_host()`, `BM25RankingEngine.rank()`
- `app/core/query_planner.py` — `_FROM_TO_SPLIT_RE`, `_AND_CLAUSE_RE`, `LightweightQueryPlanner.plan()`
- `app/core/content_extractor.py` — `_extract_table_chunks()`

---

## 3. Changes Implemented

1. **Bounded HTTP Retries (`app/utils/safe_http.py`):**
   - Added `max_transient_retries: int = 1` (exponential backoff `0.2s * 2^attempt` + jitter) for idempotent `GET` requests on `httpx.ConnectTimeout`, `httpx.ConnectError`, `httpx.RemoteProtocolError`, and HTTP `502`/`503`/`504`.
   - Permanent errors (`404`, `410`, `401`, `403`, `400`) and `POST` requests are never retried.
2. **Timeout Budgeting & Paginated Slice Caching (`app/core/webpage_fetcher.py`, `app/services/inspect_service.py`):**
   - Bounded Playwright fallback to `<= 8.0s` and per-page pagination fetches to `<= 5.0s` so `/inspect` stays under the `20s` benchmark cap.
   - Added `FetchedPage.forbids_shared_cache` so `InspectService` caches slices in `slice_cache` for public paginated pages while `Set-Cookie`, `Cache-Control: private/no-store`, `Vary: Cookie`, `login_detected`, and authenticated requests (`account is not None`) still strictly bypass shared caches.
3. **Filing-Type, Fiscal-Year & Official Spec Ranking (`app/core/ranking_engine.py`):**
   - Added `_OFFICIAL_SPEC_HOSTS` boost (`+0.12`) when `has_query_match` is true and gently demoted personal `.github.io`/`dev.to`/`medium.com` blogs (`-0.08`) when an official spec/filing domain is present in the pool.
   - Added `-0.22` penalty for `10-Q`/quarterly filings when the query asks for `10-K`/annual report, and `-0.18` penalty for 2-digit fiscal-year mismatches (`ar03`, `fy19`, `q223` vs `2023`).
4. **Multi-Hop Query Decomposition (`app/core/query_planner.py`):**
   - Enabled splitting `"X and Y"` / `"X, and Y"` when both sides contain `>= 2` meaningful tokens, and added `_FROM_TO_SPLIT_RE` (`From X to Y`).
5. **Multi-Row `<th>` Header Preservation (`app/core/content_extractor.py`):**
   - When `<thead>` is absent, `_extract_table_chunks()` now detects up to 3 leading `<th>`-only rows (strictly fewer than total rows) so multi-row table headers repeat on every chunk.

---

## 4. Tests Added and Results

- **New regression suite:** `tests/test_phase10b42_benchmark_remediation.py` (`6 passed, 1 warning in 2.32s`):
  - `test_10k_ranking_demotes_10q_and_wrong_short_fiscal_year`
  - `test_official_spec_domain_outranks_personal_github_io_blog`
  - `test_multirow_th_table_without_thead_preserves_headers`
  - `test_multihop_planner_splits_two_entity_and_from_to_queries`
  - `test_paginated_public_page_populates_slice_cache_while_private_bypasses`
  - `test_safe_http_retries_transient_504_and_connect_timeout_not_404`
- **Static & dependency checks:**
  - `python -m compileall -q app tests`: exit `0`
  - `python -m pip check`: `No broken requirements found.` (exit `0`)
- **Full pytest suite:** **`253 passed, 1 warning in 71.70s (0:01:11)`** (`PYTEST_EXIT=0`, 0 failures, 0 skipped; pre-existing `StarletteDeprecationWarning` in `fastapi/testclient.py`).

---

## 5. Remaining Known Limitations

1. **Search provider discovery ceiling:** If Tavily/Exa returns neither `sec.gov` nor an official docs URL for a query (e.g. Cloudflare-challenged `roic.ai`), ranking alone cannot promote an unretrieved URL.
2. **External anti-bot / Cloudflare interstitials:** Sites returning `Just a moment...` (`roic.ai`) or timing out under Playwright (`britannica.com`) remain inaccessible without a cleaner primary source.
3. **Live benchmark re-scoring not yet run:** Per project rules, neither `MODE=check`, `MODE=practice`, nor `MODE=final` was executed after these edits.

---

## 6. Expected Impact on Benchmark Categories

- **Blocker 1 & 7 (10-K / Annual Reports / Specs / Medal & Census Tables):** Reduced `10-Q` and wrong-year (`ar03`) misrankings, stronger `rfc-editor.org`/`sec.gov` preference, and preserved multi-row `<th>` headers.
- **Blocker 4 (Pagination) & `/open` `404`s:** Public paginated slices now persist in `slice_cache`, eliminating redundant re-fetches and `ConnectTimeout`s on `/open`.
- **Blocker 10 (Multi-Hop):** Broader entity-pair and `From X to Y` planning increases subquery coverage from `3/9` toward full multi-hop execution.
- **Reliability (`504` / `502` / `ConnectTimeout`):** Bounded `GET` retries + capped Playwright (`8s`) and pagination (`5s`) timeouts prevent `20s+` deadline overruns.
