# Phase 10B.11 — Token-Minimal Retrieval & Evidence Precision Report

**Date:** December 26, 2026  
**Branch:** `main`  
**Base commit:** `b71b5e5` (`phase 10b9`)  
**API contract:** `agent-search/1` (unchanged)  
**Benchmark quota consumed:** **0** (no `MODE=practice` or `MODE=final` run executed)  
**Environment verified:** macOS 27.2.0 arm64, Python 3.11.14 (`179 passed, 1 warning`)  
**Windows verification status:** Pending (instructions in Section 6)

---

## 1. Exact Files & Functions Changed

| File | Function(s) | Change |
|---|---|---|
| `app/core/content_extractor.py` | `_DEFAULT_COMPACT_OUTLINE_K`, `_BOILERPLATE_HEADING_RE`, `rank_slices()` | Tightened compact outline default `24 → 12` (ceiling `40 → 20`); capped repetitive `review` slices in compact outlines to `≤ 2` when unqueried (`≤ 5` when explicitly queried); added exact-body normalized duplicate suppression (full body hash so distinct multi-part chunks are never dropped); added `_YEAR_4_RE` year-exact table chunk scoring (`+2.0` matching year / `-2.2` mismatched table year); added `_FIN_STMT_SLICE_RE` vs `_ACCOUNTING_POLICY_SLICE_RE` (`+1.8` / `-1.4`) when query targets financial statements; expanded `_BOILERPLATE_HEADING_RE` (`contributor`, `posted by`). |
| `app/services/inspect_service.py` | `InspectService.__init__()` | Tightened default `compact_outline_limit` from `24 → 12`. |
| `app/core/spam_detector.py` | `SpamDetector.assess()` | Exempted structured official `/notices/`, `/recalls/`, `/advisories/`, `/bulletins/`, `/alerts/` containing an ID or ISO date from `repetitive_phrases` (preserves all other spam/affiliate/hype checks). |
| `app/core/trust_scorer.py` | `_STANDARDS_DOMAIN_RE`, `_MIRROR_AGGREGATOR_DOMAINS`, `analyze_source_authenticity()` | Recognized `supreme.justia.com`, `tile.loc.gov`, `uscourts.gov` (excluding `/educational-resources/`), `nasa.gov`, `jpl.nasa.gov`; classified `web.archive.org/web/` and `archive.org/stream/` as `mirror` (suspicious), `courtlistener.com?q=` search pages as `low_value`, `huggingface.co/datasets/` as `mirror`, and SEO summary/aggregator farms (`everybodywiki.com`, `quadrodemedalhas.com`, `versionlog.com`, `devnewsletter.com`, `vedantu.com`, `legalclarity.org`, `studicata.com`, `floridacourtrules.com`) as `mirror`; kept small independent specialist sites completely unpenalized. |
| `app/core/search_engine.py` | `_PRIMARY_SEEKING_TERMS`, `_assess_pool_quality()`, `CompositeSearchEngine.search()` | Evaluated pool quality on **top 5** candidates instead of letting ranks 6–20 dilute signals; expanded `_PRIMARY_SEEKING_TERMS` (`holding`, `opinion`, `annual`, `release`, `releases`, `chronology`, `lts`, `medals`, `census`, `laureate`, `laureates`, `pep`); **fixed a real truncation bug** by interleaving secondary-provider recoveries (Exa) with primary results so recovered canonical hits are never clipped past `cap`. |
| `app/core/ranking_engine.py` | `_latest_doc_versions_by_prefix()`, `BM25RankingEngine.rank()` | Demoted strictly older major doc-version paths (e.g. `/docs/8.2/`, `/docs/8.4/` vs `/docs/18/`) by `-0.14` unless queried; demoted `draft-*` RFCs by `-0.10` when a final `/rfc/rfc*` exists and query doesn't ask for drafts; boosted `/releases/`, `/chronology`, `/changes`, `/download`, `/events` (`+0.08`) and demoted `/blog/all` (`-0.10`) for chronology queries. |
| `app/main.py` | `lifespan()` | Added non-secret startup readiness log warning when `SEC_USER_AGENT_CONTACT` is unset (explains potential `sec.gov` 403) and INFO note when `PLAYWRIGHT_ENABLED=false`. |
| `tests/test_phase10b11_token_efficiency.py` (new) | 6 test functions | Deterministic offline regression tests covering token savings, review capping, duplicate suppression, exact-year/statement/version/RFC/chronology selection, notice spam exemption, and top-5 Exa escalation + interleaving. |

---

## 2. Before / After Token Measurements (Deterministic Fixture)

Product page fixture (`1` spec table + `1` recall/lot paragraph + `Author Bio` + `What next` + **`29` repetitive customer review cards**, modeling the Brightwell pattern from Phase 10B.10):

| Metric | Before (all extracted slices) | After (`rank_slices(..., compact=True)`) | Delta |
|---|---:|---:|---:|
| Slices exposed in outline | 33 | **4** | **−87.9%** |
| Total characters represented | 2,217 | ~308 | **~−86%** |
| Estimated tokens exposed | 571 | **77** | **−86.5%** |
| Review cards exposed (unqueried) | 29 | **2** | **−93.1%** |
| Boilerplate slices (`Author Bio`, `What next`) | 2 | **0** | **−100%** |
| Evidence retained (recall notice, lot `BW-2109`, spec table) | Present | **100% retained** | Zero loss |

Explicit `"customer reviews feedback packaging"` query still surfaces up to **5** review slices (`2 < count ≤ 5`).

---

## 3. Accuracy & Evidence-Retention Results

- **Duplicate-slice suppression bug caught & fixed:** Hashing only `norm_body[:600]` initially collapsed distinct parts of a multi-part long section (`test_phase4_inspect_open.py`); switched to hashing the full normalized body so exact duplicates collapse while all distinct multi-part chunks survive.
- **Exa tail-truncation bug caught & fixed:** When Tavily returned 20 candidates and Exa returned 1 canonical recovery (`law.cornell.edu`), appending Exa at index 21 caused `deduplicate_candidates(collected, limit=20)` to drop it. Interleaving secondary recoveries guarantees canonical hits stay inside `cap`.
- **Exact selection verified offline:**
  - `1992` Olympic medal table beats `2008` table for `"France medals 1992"`.
  - `Consolidated Balance Sheets` beats `Note 1 — Accounting Policies` for `"2023 consolidated balance sheet total assets"`.
  - `postgresql.org/docs/18/datatype-numeric.html` beats `/8.4/` and `/8.2/` (and `"8.4"` query still selects `/8.4/`!).
  - `rfc-editor.org/rfc/rfc9111.html` beats `draft-ietf-httpbis-cache/16/`.
  - `go.dev/doc/devel/release` beats `go.dev/blog/all`.
  - Official `/notices/2026-11-18` recall notice has zero `repetitive_phrases` penalty.
  - Strict `direct_search_url` isolation preserved (`empty == []`, 0 public provider calls).

---

## 4. Full Test Results (macOS 27.2.0 arm64, Python 3.11.14)

- `python -m compileall -q app tests scripts server.py`: **passed** (exit code 0)
- `python -m pip check`: **`No broken requirements found.`**
- Full `pytest -q`: **`179 passed, 1 warning in 13.91s`** (up from `173 passed`; +6 new tests in `tests/test_phase10b11_token_efficiency.py`, zero regressions across Phase 2–10B.9, Playwright, PyMuPDF, and SQLite suites).

---

## 5. Operator Configuration Instructions (No `.env` Modified)

To unlock `sec.gov` 10-K filings (0/6 loaded in both 4/55 and 8/55) and dynamic JavaScript rendering (3× JS-only `partial` warnings), set these **locally** at runtime (replace with your real contact email — never commit personal emails):

**macOS / Linux (`bash`/`zsh`):**
```bash
export PLAYWRIGHT_ENABLED=true
export SEC_USER_AGENT_CONTACT="your-name@your-domain.example"
```

**Windows (PowerShell):**
```powershell
$env:PLAYWRIGHT_ENABLED="true"
$env:SEC_USER_AGENT_CONTACT="your-name@your-domain.example"
```

**Optional `.env` keys (local only, never committed):**
```dotenv
PLAYWRIGHT_ENABLED=true
SEC_USER_AGENT_CONTACT=your-name@your-domain.example
```

---

## 6. Windows Verification Instructions & Remaining Bottlenecks

### Windows Verification
```powershell
.\.venv\Scripts\python.exe -m compileall -q app tests scripts server.py
.\.venv\Scripts\python.exe -m pip check
.\.venv\Scripts\python.exe -m pytest -q
```
Expected: `179 passed` (or `172 passed, 7 skipped` if optional Playwright/PyMuPDF are absent).

### Remaining Bottlenecks
- **Operator runtime flags unset:** Until `SEC_USER_AGENT_CONTACT` and `PLAYWRIGHT_ENABLED=true` are set locally, `sec.gov` will continue returning HTTP 403 and JS-only pages will return static warnings.
- **Official benchmark score:** Still **8/55** until an authorized practice/final run is executed.
- **Cross-request evaluator context:** In `8/55`, the evaluator issued paired single-entity `/find` calls rather than combined multi-hop queries; token savings from repeated `/open` calls across unrelated URLs depend primarily on cleaner top-5 primary sources and compact outlines.
- **Unchanged platform limits:** Scanned-PDF OCR and DNS rebinding socket IP pinning remain out of scope.
- **No secrets modified/exposed, zero quota consumed, no Git commit/push/reset/stash performed.**
