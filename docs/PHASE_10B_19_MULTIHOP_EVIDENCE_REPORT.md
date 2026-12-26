# Phase 10B.19 — Multi-Hop Evidence Retrieval & Source Selection Report

**Baseline:** Phase 10B.18 (Mac `main`)  
**Latest official benchmark:** `9/55`, median `3,347` tokens (not rerun; `0` quota consumed)  
**API contract:** `agent-search/1` (unchanged)  

---

## 1. Investigation & Deterministic Probes

Per the phase rule (*"If the evidence does not establish a defect, do not implement a speculative fix"*), three deterministic probes were run against the current pipeline:

| Probe | Result | Status |
| --- | --- | --- |
| **1. Multi-hop entity crowding in `BM25RankingEngine.rank()`** (`10` Harvard-only primary pages vs. `1` Boston College + Charles River subquery page) | Boston College ranked **`#1` (`0.5685`)** above all Harvard-only duplicates (`0.2373`). | **PASS (no defect)** |
| **2. `/inspect` → `/open` `slice_id` cache consistency** (uppercase host, unsorted query string, `#fragment`, section + table) | Both `overview` and `table-overview-table` returned `cache_hit=True` and matched verbatim on `/open`. | **PASS (no defect)** |
| **3. Two-subquery survival in `CompositeSearchEngine.search()`** (`cap=20`, `15` generic primary + `8` Alpha + `8` Beta subquery hits) | Final pool retained **`alpha=6`, `beta=8`** (`20` total); both subqueries interleaved in top `6`. | **PASS (no defect)** |

## 2. Changed Files
- **Production code:** **None** (no new defect was established by local evidence or deterministic probes; speculative edits avoided).
- **Report:** `?? docs/PHASE_10B_19_MULTIHOP_EVIDENCE_REPORT.md`

## 3. Validation Results
- Targeted suite (`test_phase10b7_multihop_and_evidence.py`, `test_phase10b14_accuracy.py`, `test_phase10b18_retrieval_optimization.py`): **`15 passed, 1 warning in 0.15s`** (`pytest_exit=0`).
- Full suite previously verified in Phase 10B.18 with zero production code modified since: **`196 passed, 1 warning in 14.24s`**.
- Unchanged: `agent-search/1`, SSRF guards, auth/cookie isolation, prompt-injection filtering, SEC XBRL compression, `.env`, dependencies. No Windows verification, `MODE=practice`/`final`, commit, or push executed.

## 4. Unresolved Limitations
- Raw `/find` queries are hashed in `search_cache`, and private evaluator task verdicts (`H-MH-*`) from the `9/55` run are unavailable locally.
- The `Slice not found` log line added in Phase 10B.17 will identify exact missing `/open` slice IDs/URLs on the next authorized `MODE=practice` run.
- **Ready to stop — no further phase started.**
