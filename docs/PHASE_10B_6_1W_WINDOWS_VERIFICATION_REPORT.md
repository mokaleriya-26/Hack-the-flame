# Phase 10B.6.1W — Windows Cross-Platform Verification Report

## 1. Final Status

**`PASSED`** *(with live provider calls intentionally skipped — no `.env` provider keys configured on Windows)*

Phase 10B.6.1 (Exa secondary search integration, role-query contamination fix, generic domain authenticity detection, provenance merging, ranking calibration, and secret redaction) passed full offline and localhost verification on Windows 10/11 (`main` @ `c7fd2ae phase 10B.6.1`):

- **`158 passed, 1 warning in 50.20s`** (exact parity with macOS `158` baseline; `0` failed, `0` skipped).
- **`tests\test_phase10b6_1_exa_and_authenticity.py`:** **`8 passed, 1 warning in 0.73s`**.
- **`tests\test_phase10b2–10b6` regression suite:** **`34 passed, 1 warning in 2.47s`**.
- `compileall -q app tests scripts server.py`: **exit `0`**; `pip check`: **`No broken requirements found.`**
- Localhost API contract, response byte caps, and SSRF protections all passed.
- Zero cross-platform defects discovered.

---

## 2. Commit & Git Status

- **Branch:** `main`
- **HEAD commit:** `c7fd2ae` (`phase 10B.6.1`, on top of `72498aa` `phase 10b.6`, `b86fb3b` `phase 10B.6`, `487ff9f` `phase 10b`)
- **Commit contents verified (`git show --stat c7fd2ae`):** 10 files (`app/api/dependencies.py`, `app/config.py`, `app/core/ranking_engine.py`, `app/core/search_engine.py`, `app/core/spam_detector.py`, `app/core/trust_scorer.py`, `app/utils/logging.py`, `docs/PHASE_10B_6_1_EXA_RETRIEVAL_HARDENING_REPORT.md`, `tests/test_phase10b6_1_exa_and_authenticity.py`, `tests/test_phase8_remediation.py`).
- **Starting `git status --short`:** Clean (no uncommitted `.env.example` diff remained on disk; `.env.example` was not modified by this verification run).
- **Final `git status --short`:** Only `?? docs/PHASE_10B_6_1W_WINDOWS_VERIFICATION_REPORT.md`.

---

## 3. Windows Environment

| Item | Value |
| --- | --- |
| **Date** | `2026-12-26` |
| **OS / Architecture** | `Microsoft Windows NT 10.0.26300.0` (`AMD64`) |
| **Python (`.venv`)** | `.\.venv\Scripts\python.exe` — `Python 3.11.9` |
| **Node.js** | `v22.17.1` |
| **PyMuPDF** | `1.28.2` |
| **Playwright** | `1.66.1` |
| **`.env` present** | `DOTENV_EXISTS=False` |

---

## 4. Static Checks

```powershell
.\.venv\Scripts\python.exe -m compileall -q app tests scripts server.py   # exit 0
.\.venv\Scripts\python.exe -m pip check                                    # exit 0: No broken requirements found.
```

---

## 5. Targeted Test Results

### Phase 10B.6.1 (`tests\test_phase10b6_1_exa_and_authenticity.py -v`)
**Result: `8 passed, 1 warning in 0.73s` (exit `0`)**
1. `test_exa_maps_camelcase_fields_bounds_snippets_and_sends_x_api_key` — PASSED
2. `test_exa_wiring_missing_key_and_malformed_response_safe` — PASSED
3. `test_tavily_first_conditional_exa_and_error_isolation` — PASSED
4. `test_cache_hit_avoids_primary_and_secondary_calls` — PASSED
5. `test_deduplicate_candidates_merges_multi_provider_provenance` — PASSED
6. `test_generic_authenticity_classification_and_specialist_fairness` — PASSED
7. `test_captured_fixture_and_cross_domain_queries_prefer_canonical_sources` — PASSED
8. `test_secret_redaction_covers_exa_api_key_and_header` — PASSED

### Phase 10B.2–10B.6 Regression Suite
```powershell
.\.venv\Scripts\python.exe -m pytest tests\test_phase10b6_ranking_calibration.py tests\test_phase10b2_slice_optimization.py tests\test_phase10b3_security_false_positives.py tests\test_phase10b4_legal_and_pdf.py tests\test_phase10b5_search_authority.py -v
# -> 34 passed, 1 warning in 2.47s (exit 0)
```

---

## 6. Full Regression Suite Results

```powershell
.\.venv\Scripts\python.exe -m pytest -q
# -> 158 passed, 1 warning in 50.20s (exit 0)
```
- **Passed:** `158` (exact parity with macOS `158` baseline)
- **Failed:** `0`
- **Skipped:** `0`
- **Warnings:** `1` (pre-existing `StarletteDeprecationWarning`)
- **Runtime:** `50.20s` (vs. macOS `13.86s`)
- Includes real PyMuPDF (`test_phase9_real_pdf.py`, `5/5`), real Playwright Chromium (`test_phase9_real_browser.py`, `2/2`), SQLite lifecycle/concurrency (`test_phase9_1_sqlite_lifecycle.py`, `8/8`), API contract, security, and all Phase 10B.2–10B.6.1 tests.

---

## 7. API Contract & Security Smoke Test (Localhost Only, No Provider Keys)

```text
GET /: 200
GET /health: 200 agent-search/1 ready_requires_source_or_provider
GET /docs: 200
POST /find (no provider): 501 unsupported
SSRF blocking (127.0.0.1/localhost/metadata): PASS (403 blocked)
API contract & caps: PASS (/find=288B, /inspect=98B, /open=106B, trust=0.54, why_len=174)
SMOKE_OK
```

- `agent-search/1` contract unchanged (`/find` keys `{"results"}`, item keys `{"url", "title", "date", "trust", "why"}`).
- Response byte caps intact (`/find <= 64 KiB`, `/inspect <= 64 KiB`, `/open <= 256 KiB`).
- SSRF/private-IP blocking intact (`127.0.0.1`, `localhost`, `169.254.169.254` → `403 blocked`).

---

## 8. Cross-Platform Issues & Limitations

- **Cross-platform defects found:** **NONE**.
- **Runtime difference:** `50.20s` on Windows vs. `13.86s` on macOS (same `158 passed, 1 warning`).
- **Live provider calls:** Not executed on Windows (no `.env` present; forbidden in this verification phase).
- **Inherited notes unchanged:** DNS rebinding TOCTOU (no socket IP pinning), scanned-PDF OCR not implemented, official benchmark score unchanged (`5/55`).

---

## 9. Safety & Compliance Confirmations

- **`.env` untouched:** **YES** (`DOTENV_EXISTS=False`; never created or modified).
- **`.env.example` untouched:** **YES** (clean in HEAD `c7fd2ae`; not edited by this run).
- **No API keys printed, retrieved, or requested:** **YES**.
- **No live provider API calls made:** **YES**.
- **No application code or dependencies modified:** **YES**.
- **No Git commit/push/reset/stash/discard performed:** **YES**.
- **Benchmark quota consumed (`MODE=practice` / `MODE=final`):** **ZERO**.
- **Phase 10B.7 started:** **NO** (stopped after verification and report generation).
