# Phase 10B.44 — Targeted Pipeline Validation Report

**Baseline Commit:** `1c07814` (`Phase 10B.43`)  
**Mode:** Validation only — **zero production code changes**, **zero benchmark runs** (`MODE=check`, `MODE=practice`, `MODE=final` not executed).  
**Harness:** FastAPI `TestClient` with isolated temporary SQLite cache (`val_10b44.db`) and `enable_evidence_tracing=True`.

---

## 1. Five-Scenario Validation Summary

| Scenario | Providers | Top Ranked URLs | Fetch / Extraction Outcome | Primary Failure Classification |
| --- | --- | --- | --- | --- |
| **A1-07** (`Boeing 2018 10-K PP&E`) | `tavily` (`20` raw) | #1 `macroaxis.com/.../Property-Plant-And-Equipment-Net` (`0.6168`)<br>#2 `sec.gov/.../a201812dec3110k.htm` (`0.5790`, `trust=0.69`) | #1 returned `403 > Access Temporarily Restricted`; #2 fetched `200`, `inspect=13.68s`, `open=13.24s` (uncached!), returned Cash Flows & Fair Value tables instead of Balance Sheet PP&E | **Ranking failure** + **Fetch/Cache miss** |
| **A2-10** (`Brown v. Board of Education`) | `tavily` (`20` raw) | #1 `laed.uscourts.gov/.../Brown.pdf` (`0.6308`, `trust=0.75`)<br>#2 `teachingamericanhistory.org/...` (`0.6194`) | #1 extracted `Page 11 (Part 1) [Holding]` (Earl Warren opinion excerpts); #2 returned `403 Just a moment...` (`slice_id=just-a-moment`) | **Search/Ranking** (`uscourts.gov` classroom PDF + Cloudflare blog ahead of `cornell.edu`/`oyez.org`) + **Challenge slice emitted** |
| **A5-12** (`Two newest Go feature series`) | `tavily`, `exa` (`40` raw, `30` deduped) | #1 `tech-insider.org/python-vs-go-2026` (`0.5826`)<br>#2 `tech-insider.org/laravel-go-beta-...` (`0.5063`)<br>#6 `go.dev/doc/devel/release` (`0.4201`, `trust=0.82`) | #1 returned `410 Gone` (`inspect=404`); #2 returned Laravel Go beta table; official `go.dev/doc/devel/release` buried at #6 | **Ranking failure** |
| **H-MH-02** (`Harvard's age when BC's longest river namesake was born`) | `tavily` (`40` raw, `30` deduped, `multihop(2)`) | #1 `dailyhive.com/vancouver/xx-fun-facts-british-columbia` (`0.5661`)<br>#2 `famousbirthdays.com/people/effy-harvard.html` (`0.5341`) | #1 had BC fun facts; #2 extracted `"Effy Harvard ... Model Birthday March 3, 1993"`; `subqueries=[]` in `TRACE` | **Query planning & Ranking failure** |
| **B9-1** (`What is a mobile kitchen`, 3 roles) | `tavily` (`20` raw per role) | `disaster_relief_coordinator`: #1 `orderingstack.com/...`<br>`festival_planner`: #1 `orderingstack.com/...`<br>`local_official`: #1 `rollingunit.us/rescue-defence/mobile-kitchen` | Both `disaster_relief_coordinator` and `festival_planner` opened the identical `what-is-a-mobile-kitchen-rental` slice (`1153` chars); `local_official` hit `warnings=['injection','injection']` on a truck spec table | **Ranking failure** (insufficient role separation at #1) |

---

## 2. Evidence-Trace Excerpts (`flame.trace`)

- **A1-07:**
  ```text
  TRACE {"request_id":"7e668aff9179","endpoint":"/find","stage":"completed","original_query":"Net property, plant and equipment in Boeing's 2018 10-K","role":null,"providers":["tavily"],"subqueries":[],"raw_candidates":20,"ranked_urls":[{"url":"https://www.macroaxis.com/financial-statements/BA/Property-Plant-And-Equipment-Net","score":0.61675,"trust":0.53},{"url":"https://www.sec.gov/Archives/edgar/data/12927/000001292719000010/a201812dec3110k.htm","score":0.579015,"trust":0.69},...]}
  TRACE {"request_id":"b2a604953ccf","endpoint":"/inspect","stage":"completed","url":"https://www.macroaxis.com/financial-statements/BA/Property-Plant-And-Equipment-Net",...,"fetch_status":403,"selected_slices":[{"slice_id":"access-temporarily-restricted","kind":"section","title":"403 > Access Temporarily Restricted"}],"warnings":["partial","login_required"]}
  ```
- **A5-12:**
  ```text
  TRACE {"request_id":"d2ca10fbdfee","endpoint":"/find","stage":"completed","original_query":"First stable releases of the two newest Go feature series","role":null,"providers":["exa","tavily"],"subqueries":[],"raw_candidates":30,"ranked_urls":[{"url":"https://tech-insider.org/python-vs-go-2026","score":0.58263,"trust":0.56},{"url":"https://tech-insider.org/laravel-go-beta-v0-4-0-14-days-pre-1-0-breaking-changes","score":0.50629,"trust":0.67},...,{"url":"https://go.dev/doc/devel/release","score":0.42011,"trust":0.82},...]}
  TRACE {"request_id":"0b8af34c06a7","endpoint":"/inspect","stage":"fetch_failed","url":"https://tech-insider.org/python-vs-go-2026",...,"status_code":404,"failure_reason":"Target URL returned HTTP 410."}
  ```
- **H-MH-02:**
  ```text
  TRACE {"request_id":"34ca255c0ca6","endpoint":"/find","stage":"completed","original_query":"Harvard's age when BC's longest river namesake was born","role":null,"providers":["tavily"],"subqueries":[],"raw_candidates":30,"ranked_urls":[{"url":"https://dailyhive.com/vancouver/xx-fun-facts-british-columbia","score":0.56611,"trust":0.58},{"url":"https://www.famousbirthdays.com/people/effy-harvard.html","score":0.53405,"trust":0.58},...]}
  ```

---

## 3. Specific Defects Identified (Evidence-Backed)

1. **Challenge/403 interstitials still emit slices (`just-a-moment`, `access-temporarily-restricted`):**
   - `SafeWebpageFetcher` detects `cloudflare_challenge` / `http_403` and sets `forbids_shared_cache=True`, yet `InspectService` still extracts and returns a 1-slice outline (`slice_id="just-a-moment"`), misleading callers into opening blocked pages.
2. **Official domains (`sec.gov`, `go.dev/doc/devel/release`) lose to noisy aggregators/blogs (`macroaxis.com`, `tech-insider.org`, `forum.opnsense.org`):**
   - `_official_domain_match_boost` (`+0.12`) is too small to overcome BM25 keyword stuffing in third-party SEO/aggregator snippets, and `macroaxis.com` / `famousbirthdays.com` / `threads.com` / `facebook.com` / `forum.*` are not demoted when official `.gov` / `.edu` / `_OFFICIAL_SPEC_HOSTS` candidates exist.
3. **10-K Balance Sheet vs. Cash Flow / Fair-Value Note confusion (`A1-07`) & uncached `/open` re-parse (`13.2s`):**
   - On `a201812dec3110k.htm`, `slice_cache` missed on `/open` (taking `13.24s`), and `rank_slices` ranked Cash Flows and Fair Value tables ahead of the Consolidated Balance Sheet (`Property, plant and equipment, net`).
4. **Multi-hop subquery traceability & entity anchoring (`H-MH-02`):**
   - `CompositeSearchEngine` sets `metadata["retrieval_step"]` without recording `metadata["subquery"]`, so `TRACE` logs `subqueries: []`.
   - Splitting `"Harvard's age when ..."` without anchoring `"Harvard University"` matched `famousbirthdays.com/people/effy-harvard.html` instead of `harvard.edu` / `wikipedia.org`.
5. **Role differentiation tie at #1 (`B9-1`):**
   - `orderingstack.com` (`Mobile Kitchen Rental Guide`) won #1 for both `disaster_relief_coordinator` and `festival_planner` because role-term tie-breaking didn't outweigh base BM25 on generic `"What is a mobile kitchen"` blog posts.

---

## 4. Recommended Fixes (For Next Implementation Phase)

1. **Reject/warn cleanly on blocked challenge pages in `InspectService`:** When `challenge_kind` is `"cloudflare_challenge"` or `page.status_code in {401, 403}` with `login_detected=True` and no real content, suppress `"just-a-moment"` / `"access-temporarily-restricted"` stub slices (or raise `BlockedSourceError` / return empty outline with `blocked`/`login_required` warning).
2. **Strengthen official-source preference & demote noisy aggregators/forums/social domains:** Increase `_OFFICIAL_SPEC_HOSTS` + `.gov`/`.edu` boost (`+0.24` when `has_query_match` is true) and demote `famousbirthdays.com`, `macroaxis.com`, `facebook.com`, `threads.com`, `forum.*` when authoritative sources exist in the pool.
3. **Fix 10-K Balance Sheet vs Cash Flow / Note ranking & `sec.gov` caching:** Boost `"Consolidated Balance Sheets"` / `"Statement of Financial Position"` when query asks for balance-sheet items (`property, plant and equipment`, `assets`, `goodwill`, `inventories`), and investigate why `sec.gov` missed `slice_cache` on `a201812dec3110k.htm` (`Set-Cookie` header from `sec.gov`).
4. **Record `metadata["subquery"]` in `CompositeSearchEngine` & expand `"Harvard"` → `"Harvard University"` context in `LightweightQueryPlanner`.**
5. **Increase role-expansion weight relative to generic blog BM25 when `processed_query.role` is active** so `disaster_relief_coordinator`, `festival_planner`, and `local_official` produce distinct #1 results.

---

## 5. Diagnostic Regression Tests Added

- Added [tests/test_phase10b44_pipeline_validation.py](file:///C:/Users/Merin%20Joys/Merin/Hackathons/flame2.0/Hack-the-flame/tests/test_phase10b44_pipeline_validation.py) (`3 passed, 1 warning in 0.27s`, `VAL_TESTS_EXIT=0`):
  - `test_trace_logging_captures_request_id_header`
  - `test_diagnostic_a2_legal_holding_and_a5_go_release_candidates`
  - `test_diagnostic_multihop_and_role_query_expansion`
