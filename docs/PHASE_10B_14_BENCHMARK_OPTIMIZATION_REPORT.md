# Phase 10B.14 — Benchmark Accuracy Optimization Report

**Project:** Hack the Flame 2.0 — Agent Search Engine  
**Base Commit:** `a227e19` (descendant of `1605024 phase 10B.13`)  
**API Contract:** `agent-search/1` (unchanged)  
**Platform Verified:** macOS (Apple Silicon), Python `3.11.14`  
**Date:** 2026-12-27  
**Previous Official Benchmark Score:** `8/55` (median `4,009` tokens/solved task; **not** rerun in this phase — `0` quota consumed)

---

## 1. Forensic Findings (Verified Against Code & Reports)

Inspected `docs/PHASE_10B_10_BENCHMARK_FORENSIC_REPORT.md`, `docs/PHASE_10B_11_TOKEN_EFFICIENCY_REPORT.md`, `data/cache.db` (non-secret summary counts only: `search_cache=197`, `page_cache=284`, `slice_cache=8,778`, `page_versions=361`, `page_warnings=218` with `partial=28`, `injection=11`, `other=2`), and the live implementations of `query_planner.py`, `query_processor.py`, `search_engine.py`, `ranking_engine.py`, `freshness_checker.py`, `trust_scorer.py`, `content_extractor.py`, `evidence_verifier.py`, and all three services.

### Confirmed Production Defects Found & Fixed

| # | Area | Confirmed Defect | Fix Applied |
|---|---|---|---|
| **1** | **Multi-hop (`0/9`)** | `CompositeSearchEngine.search()` used `collected.extend(sq_items)`, which appended multi-hop subquery recoveries past `cap=20` so `deduplicate_candidates()` silently dropped them (exact same tail-truncation bug fixed for Exa in 10B.11). | Interleaved `sq_items` with `collected` in `app/core/search_engine.py`. |
| **2** | **Multi-hop (`0/9`)** | `LightweightQueryPlanner` had three subtle bugs on paired-entity queries (e.g. *"What river flows past Harvard University and Boston College?"*): (a) `_shared_tail_topic()` leaked the capitalized noun `"College"` onto clause 1; (b) clause 2 lacked the shared predicate (`"river flows past"`); (c) `is_subquery_covered()` returned **`True`** for `"Boston College river flows past"` on a Harvard-only page because `3/5` (`60%`) shared predicate words matched! | Fixed `_shared_tail_topic()`, added `_shared_predicate_context()`, and added `_extract_subject_terms()` check inside `is_subquery_covered()` in `app/core/query_planner.py`. |
| **3** | **Role-specific (`0/4`)** | `_lacks_role_diversity()` never triggered for commercial/sales/finance/procurement/buyer roles when docs-only results dominated, and for **security** roles it wrongly treated engineering-only keywords (`limits`, `quota`, `runtime`) as security coverage. | Made `_lacks_role_diversity()` bidirectional (engineering/security vs. commercial/sales) and separated security markers from engineering markers in `app/core/search_engine.py`. Primary `base_query` remains uncontaminated. |
| **4** | **Freshness (`1/6`)** | `_TYPED_DATE_PATTERNS` in `app/core/freshness_checker.py` did not distinguish `release_date` or `archived_date`, risking archive timestamps obscuring active release dates. | Added `release_date` and `archived_date`; live assessments prefer `effective_date` / `release_date` / `publication_date` and ignore archive-only dates unless `is_historical=True`. |
| **5** | **Freshness & Authority** | `_DOC_VERSION_PATH_RE` only matched `/docs/<ver>/`, missing root-versioned official docs hosts like `docs.python.org/3.9/` vs `/3.12/` and `docs.djangoproject.com/en/4.2/` vs `/en/5.1/`. Same-host `/docs/` vs `/blog/` also had no role-aware preference. | Added `_extract_doc_version()` (`_ROOT_VERSION_PATH_RE`) and a gentle same-host `/docs/` (`+0.05`) vs `/blog/` (`-0.04`) tie-breaker for engineering/security/developer/SRE/architect roles in `app/core/ranking_engine.py`. |
| **6** | **Evidence precision & tokens** | `_BOILERPLATE_HEADING_RE` omitted common CTA/author/FAQ headings (`written by`, `get started`, `ready to get started`, `book a demo`, `contact sales`, `sign up`, `faq`). | Added them to `_BOILERPLATE_HEADING_RE` in `app/core/content_extractor.py` (still honored when explicitly queried). |

---

## 2. Files Changed

- `M  app/core/query_planner.py` — `_shared_tail_topic()`, `_shared_predicate_context()`, `_extract_subject_terms()`, `is_subquery_covered()`
- `M  app/core/search_engine.py` — bidirectional/security-strict `_lacks_role_diversity()` + multi-hop subquery interleaving
- `M  app/core/freshness_checker.py` — `release_date` & `archived_date` typed date extraction and precedence
- `M  app/core/ranking_engine.py` — `_extract_doc_version()` (root-versioned docs) + same-host `/docs/` vs `/blog/` role preference
- `M  app/core/content_extractor.py` — expanded `_BOILERPLATE_HEADING_RE`
- `?? tests/test_phase10b14_accuracy.py` — 5 new deterministic regression tests
- `?? docs/PHASE_10B_14_BENCHMARK_OPTIMIZATION_REPORT.md` — this report

### Protected Files & Security Integrity
- **Protected files diff** (`.env.example`, `requirements.txt`, `pyproject.toml`, `security_filter.py`, `safe_http.py`, `browser_manager.py`, `page_cache.py`, `find_service.py`, `inspect_service.py`, `open_service.py`, `app/schemas/`): **`0` lines changed**.
- **`.env`:** untracked (`git ls-files .env` empty); no secrets displayed or modified.
- **No new dependencies.** `agent-search/1` contract, SSRF guards, auth/cookie isolation, prompt-injection detection, `direct_search_url` isolation, and SEC XBRL compression are completely preserved.

---

## 3. Validation Results (macOS, Python `3.11.14`)

| Check | Result | Exit Code |
| --- | --- | :---: |
| `.venv/bin/python -m compileall -q app tests` | Passed | `0` |
| `.venv/bin/python -m pip check` | `No broken requirements found.` | `0` |
| `.venv/bin/python -m pytest -q` | **`189 passed, 1 warning in 13.98s`** (`+5` new tests, all 184 existing incl. Phase 10B.13 XBRL tests green) | `0` |
| Isolated `MODE=check` (`PORT=8787`, `QUERY="Python asyncio documentation"`) | `POST /find` (`200`, `393.43 ms`), `POST /inspect` (`200`, `1,821.83 ms`), `POST /open` (`200`, `3.31 ms`) → `Engine smoke check passed.` | `0` |

### Measured Live Behavior Delta (`MODE=check`)
- **Before Phase 10B.14 (`10B.13` `MODE=check`):** `url=https://docs.python.org/3.9/library/asyncio.html` (outdated Python 3.9).
- **After Phase 10B.14 (`10B.14` `MODE=check`):** `url=https://docs.python.org/uk/3.12/library/asyncio.html` (Python **3.12** ranked above 3.9!).
- **Honest observation / minor follow-up:** The live Tavily pool surfaced `/uk/3.12/` (Ukrainian localization of 3.12) alongside English docs; a small non-English locale path demotion (when the query is ASCII/English and an English counterpart exists on the same host) is a good targeted follow-up for a later phase.

---

## 4. Measured vs. Hypothesized Benchmark Impact

- **Measured (verified locally):**
  - Multi-hop subquery recovery no longer silently truncates past `cap=20`, and paired-entity queries no longer false-positive as "covered" by a single-entity page.
  - Security/engineering/sales role diversity triggering works cleanly without contaminating primary queries.
  - Root-versioned docs (verified live: Python `3.9` → `3.12`) and same-host `/docs/` vs `/blog/` rank properly.
  - Release vs. archive dates are cleanly distinguished.
  - CTA/FAQ/author headings are suppressed from compact outlines when unqueried.
- **Hypothesized (not yet measured on official evaluator):**
  - Exact benchmark score change from `8/55` (and whether Phase 10B.12 `.env` fixes + Phase 10B.13 XBRL compression + Phase 10B.14 repairs reach the target) **cannot be known** without an authorized `MODE=practice` run.
  - **Honest expectation:** Realistic jump from enabling `SEC_USER_AGENT_CONTACT` + `PLAYWRIGHT_ENABLED=true` + XBRL compression + 10B.14 fixes is likely meaningful, though `50/55` in a single pass is aggressive without inspecting the next graded practice run's actual task-level failures.

---

## 5. Remaining Weaknesses & Next Steps

1. **Locale-path preference:** In live `MODE=check`, `docs.python.org/uk/3.12/` outranked English `docs.python.org/3.12/` because both shared `/<locale>/<ver>/` structure. Consider preferring unprefixed/`/en/` docs when the query is English and both versions exist.
2. **Windows verification:** Run `compileall`, `pip check`, `pytest -q`, and `MODE=check` on Windows 10/11 (**not verified** in this macOS session).
3. **Benchmark measurement:** When ready and approved, run **one** `MODE=practice` evaluation to measure real end-to-end improvement over `8/55`. Do **not** run `MODE=final` yet.
