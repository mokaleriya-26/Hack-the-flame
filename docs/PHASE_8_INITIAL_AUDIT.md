# Phase 8 — Initial Audit (Benchmark Failure Remediation)

Date: 2026-12-26
Branch: `main`
Base commit: `cac410c` (+ uncommitted Phase 6 & Phase 7 changes, preserved untouched)
Baseline validation: `85 passed, 1 warning` on macOS `27.2.0` (`arm64`), Python `3.11.14`

## 1. Real Generalizable Weaknesses Identified in Current Code

| Area | File(s) | Weakness Found | Related Blocker(s) |
| --- | --- | --- | --- |
| Legal holding vs. party argument | `app/core/evidence_verifier.py` | `DefaultEvidenceVerifier` treats party-argument sentences (`"argued that"`, `"contends"`, `"claims"`) equally with court holdings (`"we hold"`, `"held that"`, `"we decline"`), and doesn't distinguish negative/limiting holdings clearly. | Blocker 2 (`A2-05`) |
| Buzzwords vs. actual measured data | `app/core/trust_scorer.py`, `app/core/spam_detector.py` | Mere words (`"benchmark"`, `"methodology"`) earned the same evidence boost as actual measured data (number + unit + workload/sample size); extreme hype metrics (`"1000x faster"`, `"guaranteed 99.99%"`) without methodology weren't flagged. | Blocker 6 (`B6-1`) |
| Legal/disposition headings & doc boilerplate | `app/core/content_extractor.py` | Check `rank_slices()` weighting of legal holding/disposition headings and recall/remedy/affected-range fields, plus navigation/related-article demotion. | Blockers 2, 3, 9 (`A2-05`, `B3-1`, `B9-2`) |
| Role-aware query balancing & diversity | `app/core/search_engine.py` | Inspect `CompositeSearchEngine.search()` discovery budget and interleaving between `base_query` and `role_query` candidates. | Blocker 9 (`B9-1`, `B9-2`) |
| Query ISO-8601 regex consistency | `app/core/query_processor.py` | Uses `\b(\d{4}-\d{2}-\d{2})\b` instead of `(?=$|[^\d])` (misses `2026-11-10T09:00:00Z` inside queries). | Blocker 5 (`H-FV-01`) |

## 2. Hard Constraints Verified

- Zero benchmark URLs, task IDs, product names, or expected answers will be added to production code.
- All synthetic tests in `tests/test_phase8_remediation.py` will use completely unrelated domains, cases, products, and roles.
- Zero `MODE=practice` or `MODE=final` runs will be executed.
- All 85 existing tests and the exact `agent-search/1` wire contract will remain intact.
