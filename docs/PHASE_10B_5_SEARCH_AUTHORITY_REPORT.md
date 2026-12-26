# Phase 10B.5 — Search Authority, Spam/Mirror Detection & Freshness Report

Date: 2026-12-26
Branch: `main` · Base commit: `56d2743` (`fix blockers`, on top of `d20bf95` `phase 10B.4` and `474767e` `phase 10A`)
Benchmark quota consumed: **ZERO** (no `MODE=practice`, no `MODE=final`, no commits/pushes)
`.env` modified: **NO** · Phase 10B.6 started: **NO**

---

## 1. Confirmed Defects Addressed

1. **Trust & authority gaps** (`trust_scorer.py`): missed standards bodies/regulatory repos (`rfc-editor.org`, `w3.org`, `ietf.org`, `iso.org`, `ieee.org`, `nist.gov`, `ecfr.gov`, `sec.gov`), corporate filings (`Form 10-K/Q`, `annual report`, `SEC filing`, `press release`), secondary/headnote/syndicated-copy penalties, and mild UGC forum path discounting.
2. **Copied/wrapper detection & single-affiliate fairness** (`spam_detector.py`): missed copied/syndicated/auto-generated/homework-wrapper cues; penalized a single affiliate disclosure inside substantive measured reports.
3. **Freshness edge cases** (`freshness_checker.py`): `"replaced by"` did not set `is_outdated` / `0.30` cap; future-dated announcements received `0.85` (tying active docs); incidental body-text dates (e.g., `"opened on 1995-04-12"`) were promoted to `effective_date` on non-historical queries when no header/label existed.
4. **Provider fallback early stop** (`search_engine.py`): `CompositeSearchEngine.search()` returned immediately once provider #1 yielded *any* single candidate instead of merging fallback results when fewer than `min_candidates_before_stop` (`5`) unique candidates were found.
5. **Mirror demotion** (`find_service.py`): `SourceComparator.copied_urls` added `why` notes but did not push mirrored copies behind originals in final result order.

---

## 2. Files Changed

- [trust_scorer.py](file:///Users/riyamokale/Documents/Riya/Hack%20the%20flame/Hack-the-flame/app/core/trust_scorer.py): added `_STANDARDS_DOMAIN_RE`, `_SECONDARY_SUMMARY_RE` (`-0.14`), `_FORUM_UGC_RE` (`-0.04`), and expanded `_PRIMARY_EVIDENCE_RE` (filings, standards, judicial terms). Trust stays strictly in `[0.05, 0.95]` (`0–1` contract) with conservative TLD weights so small independent sources aren't demoted and irrelevant authoritative pages still fail BM25 gating.
- [spam_detector.py](file:///Users/riyamokale/Documents/Riya/Hack%20the%20flame/Hack-the-flame/app/core/spam_detector.py): added `_COPIED_OR_SCRAPED_RE` (`copied_or_wrapper` penalty up to `0.28`); skipped `affiliate_heavy` when only 1 affiliate phrase appears inside a report with `>= 2` measured evidence indicators.
- [freshness_checker.py](file:///Users/riyamokale/Documents/Riya/Hack%20the%20flame/Hack-the-flame/app/core/freshness_checker.py): added `"replaced"` (`replaced by`) to `status_flags` & `is_outdated` cap (`<= 0.30`); capped future effective announcements at `0.72` (below active current rules); restricted unlabeled body-text date fallback strictly to `is_historical=True` (undated otherwise).
- [search_engine.py](file:///Users/riyamokale/Documents/Riya/Hack%20the%20flame/Hack-the-flame/app/core/search_engine.py): added `min_candidates_before_stop: int = 5` to `CompositeSearchEngine`; preserves primary results and merges fallback results when fewer than 5 unique candidates exist (zero extra requests when provider #1 already returns `>= 5`).
- [find_service.py](file:///Users/riyamokale/Documents/Riya/Hack%20the%20flame/Hack-the-flame/app/services/find_service.py): gently orders `report.copied_urls` behind non-copied originals while keeping `why` notes and `<= 64 KiB` / `<= 10` result caps intact.
- Added [test_phase10b5_search_authority.py](file:///Users/riyamokale/Documents/Riya/Hack%20the%20flame/Hack-the-flame/tests/test_phase10b5_search_authority.py) (`6` offline evaluation tests using unrelated synthetic domains/data).

---

## 3. Offline Evaluation Coverage & Results (`tests/test_phase10b5_search_authority.py`)

All `6/6` tests passed:
1. Official RFC standards spec beats SEO listicle and keyword-stuffed spam.
2. Original court opinion beats headnote summary and homework wrapper.
3. Small credible independent lab report beats popular affiliate fluff; single affiliate disclosure inside measured review is NOT flagged `affiliate_heavy`.
4. Copied/syndicated mirror demoted behind original official notice and does NOT inflate `independent_clusters` (`1`, not `3`).
5. Freshness: `replaced by` → `is_outdated=True` (`<= 0.30`), active current rule outranks future effective date, incidental body-text date returns `effective_date=None` on non-historical queries, historical query preserves `>= 0.70` for `1992` charter.
6. `CompositeSearchEngine` merges fallback candidates when primary returns only `1` result while preserving primary result & `origin` provenance.

---

## 4. Verification Results (macOS `27.2.0 arm64`, Python `3.11.14`)

- `.venv/bin/python -m compileall -q app tests scripts server.py` → **exit code 0**
- `.venv/bin/python -m pip check` → **`No broken requirements found.`**
- `.venv/bin/python -m pytest -q` → **`144 passed, 1 warning in 13.95s`** (`138` baseline + `6` new Phase 10B.5 tests; pre-existing `StarletteDeprecationWarning`)
  - Phase 10B.2 (`6/6`), 10B.3 (`6/6`), 10B.4 (`10/10`), 10B.5 (`6/6`), real Playwright (`2/2`), real PyMuPDF (`5/5`), SQLite (`8/8`), and API contract tests all **PASS**.
- **Live `/find` smoke test (`127.0.0.1:8793`):**
  - `POST /find` (`"RFC 9110 HTTP semantics caching"`, `role="engineering"`) → `200`, `2,946 B` (`<= 65,536 B`), `10` results, all `trust` in `[0, 1]`, all `why <= 300`.
  - SSRF `/inspect` `http://127.0.0.1:8793/` → **`403 blocked`**.
- **Performance:** zero extra HTTP calls on `/find` ranking/comparison; fallback merges only when provider #1 returns `< 5` unique candidates.

---

## 5. Windows 10/11 Verification Checklist (Pending)

```powershell
.\.venv\Scripts\python.exe -m compileall -q app tests scripts server.py
.\.venv\Scripts\python.exe -m pip check
.\.venv\Scripts\python.exe -m pytest tests\test_phase10b5_search_authority.py -v
.\.venv\Scripts\python.exe -m pytest -q
```

---

## 6. Remaining Limitations & Confirmations

- **Live Tavily ranking variance:** On the live smoke query `"RFC 9110 HTTP semantics caching"` (`role="engineering"`), Tavily (`search_depth="basic"`) surfaced a blog post (`rabinarayanpatra.com/...`, `trust=0.65`) at rank 1 ahead of official RFC hosts — addressed in future Phase 10B.6 (role expansion, multi-hop retrieval, and optional `TAVILY_SEARCH_DEPTH` tuning).
- **Windows 10/11 runtime:** pending execution on Windows.
- **Confirmations:** `.env` untouched · benchmark quota consumed: **ZERO** · no commits or pushes made · Phase 10B.6 not started.

*Stopped after Phase 10B.5 as instructed.*
