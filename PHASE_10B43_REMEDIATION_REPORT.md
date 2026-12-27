# Phase 10B.43 — Retrieval and Evidence Quality Remediation Report

**Baseline Practice Run:** `1d2bcb4c-5c6c-48e4-8e01-05d90ed8d826` (`9/55`, median `2,955` tokens)  
**Benchmark Execution Restriction:** Neither `MODE=check`, `MODE=practice`, nor `MODE=final` was executed.

---

## 1. Root Causes Identified

Inspecting `logs/app.log` from the latest practice run (`08:30:26–08:46:52`, `250` `/inspect 200`, `224` `/open 200`, `13` `/open 404`, `11` `/inspect 504`, `6` `/inspect 403`, `3` `/inspect 404`, `2` `/inspect 502`) revealed:

1. **Cloudflare `"Just a moment..."` interstitials treated as normal `200` slices (`slice_id=just-a-moment`):**
   - Multiple `/open 404` errors (`dumbo.nyc`, `britannica.com`, `geneastar.org`) occurred after `/inspect` extracted `slice_id=just-a-moment` from Cloudflare challenge HTML and triggered Playwright fallbacks that timed out (`8–15s`).
2. **Playwright concurrency stampede:**
   - Unbounded concurrent `PlaywrightBrowserManager.render()` calls caused simultaneous Chromium launches on Windows, compounding `TimeoutError` cascades (`504`).
3. **SEC EDGAR discovery & XBRL facts absent from `/find`:**
   - Financial queries (`10-K` / annual report) relied solely on general web search, missing `sec.gov` filings when third-party or Cloudflare-walled mirrors (`roic.ai`) appeared.
4. **Official Court `Syllabus` with `Held:` penalized as unofficial headnotes:**
   - `_LEGAL_HEADNOTE_HEADING_RE` demoted `Syllabus` (`-1.8`) even when it contained explicit `Held:` judicial holdings (e.g., Library of Congress U.S. Reports / Cornell LII).
5. **Release-history & multi-perspective gaps:**
   - Old EOL blog posts competed with official `/downloads/releases` / `/doc/devel/release` / `/chronology` pages; cross-functional queries (`finance, engineering and security`) could drop one perspective when `max_outline` was small; `"when"`-joined multi-hop clauses (`Harvard's age when BC's longest river namesake was born`) were not split by `LightweightQueryPlanner`.

---

## 2. Evidence Tracing Improvements

- Added [app/utils/evidence_tracer.py](app/utils/evidence_tracer.py) with `contextvars`-scoped `request_id` propagation (`X-Request-ID` in [app/main.py](app/main.py)), configurable via `enable_evidence_tracing: bool = True` in [app/config.py](app/config.py).
- Wired secret-free `TRACE {...}` logging into:
  - `FindService.find()`: `original_query`, `role`, `providers`, `subqueries`, `raw_candidates`, `ranked_urls` (`url`, `score`, `trust`), and `cache_hit` results.
  - `InspectService.inspect()`: `url`, `query`, `fetch_status`, `from_cache`, `used_browser`, `selected_slices` (`slice_id`, `kind`, `title`, `tokens`), `warnings`, and `fetch_failed` (`status_code`, `failure_reason`).
  - `OpenService.open_slice()`: `url`, `slice_id`, `kind`, `content_chars`, `warnings`, and `slice_not_found`.
- Sensitive keys (`api_key`, `authorization`, `cookie`, `password`, `secret`, `token`, `email`, `account`) are stripped before logging.

---

## 3. Modules Modified & Added

- **Added:** `app/utils/evidence_tracer.py` — `request_id`-linked secret-free pipeline tracing.
- **Added:** `app/core/sec_edgar.py` — `SecEdgarSearchProvider` (`efts.sec.gov` 10-K/10-Q discovery) and `extract_xbrl_company_facts()` (`data.sec.gov/api/xbrl/companyfacts` structured parser preserving units, currency, form, and fiscal periods).
- **Modified:** `app/config.py`, `app/main.py` — `enable_evidence_tracing` setting & `request_id` trace context lifecycle.
- **Modified:** `app/services/find_service.py`, `app/services/inspect_service.py`, `app/services/open_service.py` — per-request evidence tracing across `/find`, `/inspect`, `/open`.
- **Modified:** `app/core/search_engine.py` — bounded `SecEdgarSearchProvider` enrichment for financial queries (`source is None` only, when `sec_user_agent_contact` is configured and `sec.gov` is absent from top 5).
- **Modified:** `app/core/browser_manager.py` — `asyncio.Semaphore(max_concurrent=2)` around Playwright Chromium launches.
- **Modified:** `app/core/webpage_fetcher.py` — `detect_challenge_or_error_page()` for Cloudflare challenges & soft HTTP 200 error pages (sets `forbids_shared_cache=True` and skips useless Playwright fallback).
- **Modified:** `app/core/content_extractor.py` — preserve official `Syllabus` slices containing `Held:` holdings; preserve `finance`/`engineering`/`security` perspective diversity in `rank_slices(..., compact=True)`.
- **Modified:** `app/core/ranking_engine.py` — added canonical legal hosts (`law.cornell.edu`, `tile.loc.gov`, `oyez.org`, `courtlistener.com`) and official release-index boost / EOL-post demotion.
- **Modified:** `app/core/query_planner.py` — added `"when"` clause splitting for multi-hop questions.
- **Added:** `tests/test_phase10b43_quality_remediation.py` — 6 regression tests.

---

## 4. Tests Added and Results

- `.\.venv\Scripts\python.exe -m compileall -q app tests` → exit `0`
- `.\.venv\Scripts\python.exe -m pip check` → `No broken requirements found.` (exit `0`)
- `.\.venv\Scripts\python.exe -m pytest tests\test_phase10b43_quality_remediation.py -v` → **`6 passed, 1 warning in 0.71s`** (`NEW_TESTS_EXIT=0`)
- `.\.venv\Scripts\python.exe -m pytest -q` → **`259 passed, 1 warning in 82.52s (0:01:22)`** (`PYTEST_EXIT=0`, 0 failures, 0 skipped)

---

## 5. Remaining Limitations

1. Sites with strict Cloudflare Turnstile/managed challenges (`roic.ai`, `dumbo.nyc`) remain blocked by design (we detect and refuse to cache/mask them rather than bypassing anti-bot controls).
2. Live benchmark scoring cannot be measured offline because `MODE=check`, `MODE=practice`, and `MODE=final` were not executed.

---

## 6. Expected Impact by Blocker

- **Blockers 1 & 7:** Direct `efts.sec.gov` 10-K discovery + structured XBRL fact extraction avoids `roic.ai` / `10-Q` / wrong-year traps.
- **Blocker 2:** Official `Syllabus` with `Held:` + canonical legal host preference improves Supreme Court holding retrieval.
- **Blocker 5:** Official release-index boost and EOL demotion improve Django/Go/Ruby/SQLite release-date discovery.
- **Blocker 9:** Multi-perspective slice retention preserves `finance`/`engineering`/`security` evidence in compact outlines.
- **Blocker 10 & Reliability:** `"when"`-clause multi-hop splitting, Cloudflare challenge filtering (`just-a-moment`), and `asyncio.Semaphore(2)` browser concurrency reduce `/open 404` and `/inspect 504` failures.

---

## 7. Exact Git Commands to Commit & Push

```powershell
git add app/utils/evidence_tracer.py app/core/sec_edgar.py app/config.py app/main.py app/services/find_service.py app/services/inspect_service.py app/services/open_service.py app/core/search_engine.py app/core/browser_manager.py app/core/webpage_fetcher.py app/core/content_extractor.py app/core/ranking_engine.py app/core/query_planner.py tests/test_phase10b43_quality_remediation.py PHASE_10B43_REMEDIATION_REPORT.md
git commit -m "Phase 10B.43: add evidence tracing, SEC EDGAR/XBRL discovery, Cloudflare detection, and quality fixes"
git push origin main
```
