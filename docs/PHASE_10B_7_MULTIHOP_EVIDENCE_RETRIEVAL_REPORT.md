# Phase 10B.7 — Multi-Hop Retrieval & Evidence Quality Report

**Date:** December 26, 2026  
**Branch:** `main`  
**Base commit:** `a94dbf0` (`phase 10b61`, descendant of `c7fd2ae phase 10B.6.1`)  
**API contract:** `agent-search/1` (unchanged)  
**Benchmark quota consumed:** **0** (no `MODE=practice` or `MODE=final` run executed)  
**Environment verified:** macOS 27.2.0 arm64, Python 3.11.14 (`165 passed, 1 warning`)  
**Windows verification status:** Pending (no Windows 10B.7 run executed in this session)

---

## 1. Exact Files Changed

| File | Summary |
|---|---|
| `app/core/query_planner.py` (new) | Deterministic, LLM-free `LightweightQueryPlanner`, `QueryPlan`, `SubQuery`, and `is_subquery_covered()`. |
| `app/config.py` | Added bounded multi-hop controls: `multihop_enabled=True`, `multihop_max_subqueries=2` (cap 3), `multihop_time_budget_seconds=4.0`. |
| `app/core/search_engine.py` | Integrated gap-driven multi-hop subquery retrieval into `CompositeSearchEngine.search()` (primary provider only, within time budget, merges via `deduplicate_candidates()`, tags `metadata["retrieval_step"]`, updates `provider_signature` with `nomh` when disabled). |
| `app/api/dependencies.py` | Wired `multihop_enabled`, `multihop_max_subqueries`, and `multihop_time_budget_seconds` into `CompositeSearchEngine`. |
| `app/core/evidence_verifier.py` | Added `SourceEvidenceRecord`, `MultiSourceVerificationReport`, `superseded` status, `authenticity_kind`/`source_date`/`is_stale`/`records` fields on `EvidenceAssessment`, and `verify_claims_across_sources()`. |
| `app/core/source_comparator.py` | Added exact body-text fingerprint comparison (`content_fingerprint("", s.text)`) so relabeling a verbatim copy with a different title cannot fake independent corroboration, while avoiding false matches across differing numeric values. |
| `app/core/content_extractor.py` | Added headerless adjacent-page PDF table continuation (prepends previous table's header row and inherits caption when column count matches and row looks like data); added row-level value/identifier bonus in `rank_slices()` so queries for specific values retrieve the containing table row chunk. |
| `app/services/open_service.py` | Passed resolved `source_date=date_value` into `evidence_verifier.verify(...)`. |
| `tests/test_phase10b7_multihop_and_evidence.py` (new) | Added 7 deterministic offline test functions covering all Phase 10B.7F requirements. |

---

## 2. Query Planning & Decomposition Behavior

- **Single-hop fast path:** Ordinary questions (e.g., `"FastAPI request validation documentation"`) return `is_multi_hop=False` and `subqueries=[]`, resulting in **1 provider call** and zero planning overhead.
- **Multi-hop detection (zero paid LLM):** Detects comparison queries (`Compare X and Y`, `difference between X and Y`, `X vs Y`), multi-question prompts (`?` × 2+), multiple formal identifiers (`CVE-2024-5535` and `CVE-2024-6119`, `RFC 9110` and `RFC 9111`, multiple legal cases), and chained multi-fact clauses (`;`, `as well as`, `along with`, `and what/when/how`).
- **Preservation:** Exact legal citations, RFC/CVE/ISO/IEEE/PEP IDs, `Form 10-K/Q`, version numbers, case names, and dates remain intact inside primary and subquery strings.
- **No role contamination:** Role expansion remains strictly in ranking, never injected into primary or subquery strings.
- **Bounds:** `max_subqueries=2` (hard ceiling `3`).

---

## 3. Multi-Hop Retrieval Architecture

1. Runs the exact normalized primary query first (`Tavily` primary, conditional `Exa` fallback per Phase 10B.6.1).
2. Evaluates `is_subquery_covered(subquery, deduped_result)` for each planned subquery (checks identifier presence and ≥60% focus-term coverage in `title + url + snippet`).
3. If all subqueries are already covered, **stops immediately (0 extra calls)**.
4. Runs only uncovered subqueries against the **primary provider only** within `multihop_time_budget_seconds` (`4.0s` default). Failing subqueries are isolated and never discard primary results.
5. Merges and deduplicates via `deduplicate_candidates()`, preserving `metadata["providers"]`, `provider_count`, and `metadata["retrieval_step"]` (`"primary"` vs `"subquery"`).
6. Does **not** crawl full pages inside `/find`.

---

## 4. Evidence Verification & Corroboration Behavior

- **`DefaultEvidenceVerifier.verify()`** now preserves `authenticity_kind`, `source_date`, `is_stale`, and structured `SourceEvidenceRecord` items alongside `trust_score`, exact substring `supporting_quotes`, `status`, `conflicts`, `summary`, and `warnings`.
- **Statuses supported:** `supported`, `related_only`, `missing_evidence`, `contradictory`, `superseded`, `unqueried`.
- **`verify_claims_across_sources()`:**
  - Evaluates a claim across multiple sources using `SourceComparator` + `DefaultEvidenceVerifier`.
  - Excludes copied/mirrored sources (including retitled verbatim copies via exact body fingerprint) from independent corroboration counts.
  - Requires ≥2 independent supporting clusters and zero conflicts to mark `corroborated=True`.
  - Surfaces conflicting numeric/date details together with source dates.
  - Reports missing evidence honestly with empty quotes (never fabricates quotes).
  - Detects explicit `superseded by` / `replaced by` / `repealed by` / `deprecated in favor of` cues with `outdated` warning.
- **`SourceComparator` fix verified:** A retitled verbatim copy (`"NVD"` vs `"Mirror"` with identical body `"CVE-2024-6119 is fixed in version 3.3.2."`) now returns `supporting_clusters=1, corroborated=False` while numeric conflicts (`5 weeks` vs `17 weeks`, `12` vs `14`, etc.) remain cleanly flagged.

---

## 5. Table & PDF Improvements

- **HTML & PDF table row targeting:** `rank_slices()` boosts `kind="table"` chunks whose **data rows** (not just repeated caption/headers) contain queried tokens (`+0.75 * row_hits`, capped at `+2.0`). Large tables retain repeated captions and column headers across all chunks.
- **Headerless multi-page PDF table continuation:** When an adjacent page (`page_idx == prev_table_info[3]`) starts with a table lacking a new caption, matching column count (`>= 2`), and containing numeric data cells while the previous header was non-numeric, the extractor prepends the previous table's header row, inherits the caption, labels the title `(cont. from p. N)`, and leaves missing cells blank.

---

## 6. Validation Results (macOS 27.2.0 arm64, Python 3.11.14)

- `python -m compileall -q app tests scripts server.py`: **passed** (exit code 0)
- `python -m pip check`: **`No broken requirements found.`**
- `pytest -q`: **`165 passed, 1 warning in 14.05s`** (up from `158 passed`; +7 new tests in `tests/test_phase10b7_multihop_and_evidence.py`, zero regressions across Phase 2–10B.6.1, Playwright, PyMuPDF, and SQLite suites).
- **Retitled copy verification:** `VERIFY RETITLED COPY: status=supported supporting_clusters=1 corroborated=False`
- **Local multi-hop `/find` → `/inspect` → `/open` smoke test (offline, mocked providers, temp SQLite DB):**
  - `POST /find` (`"CVE-2024-5535 and CVE-2024-6119 affected versions"`, `role="security"`): `200 OK`, `results=6`, `2,090 B`, `queries_sent=2` (`['CVE-2024-5535 and CVE-2024-6119 affected versions', 'CVE-2024-6119 affected versions']`), recovered `https://nvd.nist.gov/vuln/detail/CVE-2024-6119` via gap-driven subquery.
  - `POST /inspect`: `200 OK`, `outline=2`, `233 B`, `top_kind=table`, `table_slice=table-affected-version-matrix`.
  - `POST /open`: `200 OK`, `kind=table`, `slice_id=table-affected-version-matrix`, `160 chars`, `262 B`, `1.73 ms` slice cache hit, row `CVE-2024-6119 | 3.0.0-3.3.1 | 3.3.2` preserved intact.

---

## 7. Provider Cost & Latency Controls

- Single-hop queries make **0** extra subquery calls.
- Multi-hop queries run **at most 2** uncovered subqueries (`multihop_max_subqueries=2`), on the **primary provider only**, within a `4.0s` time budget.
- Exa remains optional and is **never** called on cache hits, sufficient clean primary pools, or multi-hop subquery fan-out.
- No mandatory paid LLM added.

---

## 8. Remaining Limitations & Confirmations

- **Official benchmark score:** Still **5/55** until an authorized practice/final run is executed.
- **Windows verification:** Not executed in this macOS session; run `pytest -q` on Windows before finalizing cross-platform status.
- **Unchanged platform limits:** Scanned-PDF OCR and DNS rebinding socket IP pinning remain out of scope.
- **Secrets & quota confirmation:** Zero `.env` edits, zero secrets printed/logged/exposed, zero `MODE=practice`/`MODE=final` runs executed, **0 benchmark quota consumed**, no Git commit/push/reset/stash performed.

### Current Git Status

See final turn message for exact `git status --short`.
