# Phase 10B.18 — Retrieval Accuracy Optimization Report

**Baseline:** Phase 10B.17 (Mac `main`)  
**Latest benchmark:** `9/55`, median `3,347` tokens (not rerun; `0` quota consumed)  
**API contract:** `agent-search/1` (unchanged)  

---

## 1. Three Confirmed Defects Fixed

1. **Edition-year tie-breaking (`app/core/ranking_engine.py`)**
   - **Root cause (reproduced):** For recency queries without an explicit year (e.g. `"ACL anthology newest main conference proceedings"`), `aclanthology.org/events/acl-2025/` and `aclanthology.org/events/acl-2026/` tied identically at `0.8728`, so `acl-2025/` won alphabetically (`'5' < '6'`).
   - **Fix:** When `prefers_freshness and not is_historical` and the query specifies no 4-digit year, boost candidates matching the pool's newest edition year (`+0.06`) and gently demote older edition years (`-0.06`). Explicit historical year queries still honor their requested year.

2. **English vs. non-English locale path preference (`app/core/ranking_engine.py`)**
   - **Root cause (reproduced live in Phase 10B.14 `MODE=check` and deterministically):** `docs.python.org/3.12/library/asyncio.html` (`1.0019`) beat `docs.python.org/uk/3.12/library/asyncio.html` (`0.9972`) by only `0.0047`.
   - **Fix:** For ASCII/English queries, gently demote non-English localized paths (`_NON_EN_LOCALE_PATH_RE`, `-0.08`) when an unprefixed/English candidate exists on the same host.

3. **Embedded-userinfo URLs unpenalized in trust/authenticity (`app/core/trust_scorer.py`)**
   - **Root cause (reproduced):** `https://amir-raza@medium.com/...` (observed timing out twice in Phase 10B.17 Playwright logs) received `trust=0.53` with no authenticity penalty.
   - **Fix:** In `analyze_source_authenticity()`, classify URLs with `parsed.username` or `parsed.password` as `low_value` (`is_suspicious=True`, `trust_delta=-0.20`).

---

## 2. Exact Files Changed
- `M  app/core/ranking_engine.py` — edition-year recency tie-breaker + same-host non-English locale path demotion
- `M  app/core/trust_scorer.py` — embedded-userinfo authenticity penalty
- `?? tests/test_phase10b18_retrieval_optimization.py` — 3 deterministic regression tests
- `?? docs/PHASE_10B_18_RETRIEVAL_OPTIMIZATION_REPORT.md` — this report

---

## 3. Before / After Deterministic Behavior
| Case | Before | After |
| --- | --- | --- |
| `"ACL anthology newest main conference proceedings"` | `acl-2025` tied `acl-2026` (`0.8728` vs `0.8728`, `acl-2025` won) | **`acl-2026` ranks #1**, `acl-2025` #2, `2023` #3; explicit `2023` query still ranks `2023` #1 |
| `"Python asyncio documentation"` | `3.12` (`1.0019`) vs `/uk/3.12` (`0.9972`, gap `0.0047`) | **`3.12` ranks #1 with gap `>= 0.05` over `/uk/3.12`** |
| `https://amir-raza@medium.com/...` | `trust=0.53`, not flagged suspicious | **`kind="low_value"`, `is_suspicious=True`, `trust < 0.45`** |

---

## 4. Full Validation Results (macOS, Python `3.11.14`)
- Targeted `tests/test_phase10b18_retrieval_optimization.py`: **`3 passed, 1 warning in 0.01s`**
- `.venv/bin/python -m compileall -q app tests`: exit `0`
- `.venv/bin/python -m pip check`: `No broken requirements found.` (exit `0`)
- Full `.venv/bin/python -m pytest -q` (once): **`196 passed, 1 warning in 14.24s`** (`pytest_exit=0`)
- Unchanged: `agent-search/1`, SSRF guards, account/cache isolation, prompt-injection protections, SEC XBRL compression, `.env`, dependencies. No `MODE=practice`/`final`, Windows verification, commit, or push executed.

## 5. Remaining Benchmark Weaknesses
- Actual impact on `9/55` (multi-hop `0/9`, role `0/4`, evidence `1/9`, freshness `1/6`, whole-page `3/15`) requires an authorized `MODE=practice` run with per-task verdicts.
- Windows verification deferred until a batched multi-phase check per instructions.
