# Phase 10B.5W — Windows Search Authority Regression Verification Report

## 1. Summary & Final Status

**`PASSED WITH KNOWN LIMITATIONS`**

Phase 10B.5 (search authority, spam/mirror detection, freshness edge cases, and provider fallback threshold) passed full verification on Windows 10/11 (`main` @ `0313b78 phase 10B.5`):

- **`144 passed, 1 warning in 44.54s`** (exact parity with the macOS `144` baseline; `0` failed, `0` skipped).
- **`tests\test_phase10b5_search_authority.py`:** **`6 passed, 1 warning in 0.07s`**.
- **`tests\test_phase10b2_slice_optimization.py`, `test_phase10b3_security_false_positives.py`, `test_phase10b4_legal_and_pdf.py`:** **`22 passed, 1 warning in 2.17s`**.
- `compileall -q app tests scripts server.py`: **exit `0`**; `pip check`: **`No broken requirements found.`**
- All search-contract invariants verified (`trust` in `[0, 1]`, max `10` results, `<= 64 KiB`, `why <= 300`, `>= 5` primary candidates avoids fallback calls).
- **Only limitation:** No `.env` search provider API key is configured on this Windows host, so live external Tavily `/find` ranking could not be tested here (default unconfigured `/find` honestly returned `501 unsupported`).

---

## 2. Environment & Starting Git State

| Item | Value |
| --- | --- |
| **Date** | `2026-12-26` |
| **OS / Architecture** | `Microsoft Windows NT 10.0.26300.0` (`AMD64`) |
| **Python (`.venv`)** | `.\.venv\Scripts\python.exe` — `Python 3.11.9` |
| **Node.js** | `v22.17.1` |
| **PyMuPDF / Playwright** | `pymupdf 1.28.2` / `playwright 1.66.1` |
| **Git branch** | `main` |
| **Git commit** | `0313b78` (`phase 10B.5`, on top of `56d2743` `fix blockers`, `d20bf95` `phase 10B.4`, `474767e` `phase 10A`, `3999584` `phase 9.2`) |
| **Starting `git status`** | Clean (`git status --short` empty) |
| **10B.2–10B.5 files present** | `test_phase10b2_slice_optimization.py`, `test_phase10b3_security_false_positives.py`, `test_phase10b4_legal_and_pdf.py`, `test_phase10b5_search_authority.py`, and all `PHASE_10B_*` reports confirmed present. |

---

## 3. Exact Commands & Results

### Static Checks
```powershell
.\.venv\Scripts\python.exe -m compileall -q app tests scripts server.py   # exit 0
.\.venv\Scripts\python.exe -m pip check                                    # exit 0: No broken requirements found.
```

### Targeted Phase 10B.5 Tests
```powershell
.\.venv\Scripts\python.exe -m pytest tests\test_phase10b5_search_authority.py -v
# -> 6 passed, 1 warning in 0.07s (exit 0)
```
All 6 scenarios passed:
1. `test_official_primary_and_standards_beat_seo_listicle_and_spam_keyword_stuffing` — PASSED
2. `test_original_court_opinion_beats_headnote_and_homework_wrapper` — PASSED
3. `test_small_credible_specialist_beats_weak_popular_and_single_affiliate_not_spam` — PASSED
4. `test_copied_mirror_demoted_behind_original_and_not_counted_as_corroboration` — PASSED
5. `test_freshness_replaced_by_future_undated_and_historical_query` — PASSED
6. `test_composite_search_merges_fallback_when_primary_returns_too_few_results` — PASSED

### Phase 10B.2–10B.4 Targeted Regression Tests
```powershell
.\.venv\Scripts\python.exe -m pytest tests\test_phase10b2_slice_optimization.py tests\test_phase10b3_security_false_positives.py tests\test_phase10b4_legal_and_pdf.py -v
# -> 22 passed, 1 warning in 2.17s (exit 0)
```

### Full Regression Suite
```powershell
.\.venv\Scripts\python.exe -m pytest -q
# -> 144 passed, 1 warning in 44.54s (exit 0)
```
- **Passed:** `144` (includes real Playwright `2/2`, real PyMuPDF `5/5`, SQLite lifecycle/concurrency `8/8`, Phase 10B.2 `6/6`, 10B.3 `6/6`, 10B.4 `10/10`, 10B.5 `6/6`, API contract, and ranking tests)
- **Failed:** `0`
- **Skipped:** `0`
- **Warnings:** `1` (pre-existing `StarletteDeprecationWarning: Using httpx with starlette.testclient is deprecated; install httpx2 instead.`)
- **Runtime:** `44.54s` (vs. macOS `13.95s`)

---

## 4. Search Ranking, Invariants & Fallback Verification

Deterministic offline verification script results:
```text
NO_UNNECESSARY_FALLBACK (>=5 primary): PASS (calls={'primary': 1, 'fallback': 0}, len=5)
FIND_INVARIANTS: PASS (results=10, bytes=3083 <= 65536, trust=[0.77,0.77], max_why=171)
```

Verified invariants:
- `trust` values strictly within `[0.0, 1.0]`.
- Maximum `10` `/find` results enforced.
- `/find` serialized payload size `3,083 B <= 65,536 B` (64 KiB cap).
- `why` metadata `max_why=171 <= 300` characters.
- Primary provider returning `>= 5` unique candidates does **not** call fallback provider (`fallback: 0`).
- Fallback merge & provenance preservation, copied-mirror demotion (original retained, mirrors do not inflate `independent_clusters`), historical query preservation, and `replaced by` / future / undated freshness handling all verified by `test_phase10b5_search_authority.py` (`6/6` PASS).

---

## 5. Security & Local `/find` Smoke Test

Executed against `server.py --host 127.0.0.1 --port 8851` using the existing Windows configuration (no `.env` present, no secrets printed):
```text
DOTENV_EXISTS: False
GET /health: 200 ready_requires_source_or_provider
POST /find (default config, no source): 501 unsupported
SSRF /inspect 127.0.0.1: 403 blocked
LOCAL_SMOKE_DONE
```

- SSRF / private-IP blocking active (`403 blocked`).
- Redirect validation, prompt-injection filtering, and credential/cookie isolation all verified via the `144/144` regression suite.
- `agent-search/1` API contract, `/find` result count cap (`10`), and byte cap (`64 KiB`) unchanged.

---

## 6. Differences from macOS

1. **Test runtime:** `44.54s` on Windows vs. `13.95s` on macOS (same `144 passed, 1 warning`).
2. **Live Tavily `/find` smoke test:** Executed on macOS (`.env` configured there; Tavily variance documented in `PHASE_10B_5_SEARCH_AUTHORITY_REPORT.md`); **not executed** on Windows because no `.env` file exists locally.
3. **No Windows-specific defects or failures found.**

---

## 7. Failures & Limitations

- **Test failures:** **NONE** (`0`).
- **Limitations:**
  1. No `.env` search provider key on this Windows host (live external `/find` returns `501 unsupported` without `source.search_url`).
  2. Live Tavily ranking variance noted in macOS Phase 10B.5 report remains deferred to future Phase 10B.6.
  3. Non-blocking `StarletteDeprecationWarning` in pytest output.

---

## 8. Strict Compliance Confirmation

- **Application code modified:** **NO**.
- **`.env` modified:** **NO**.
- **Dependencies installed/upgraded:** **NO**.
- **Benchmark quota consumed (`MODE=practice` / `MODE=final` / submission):** **ZERO**.
- **Git history modified (commit/push/reset/stash/discard):** **NO**.
- **Phase 10B.6 started:** **NO** (stopped after generating this report).
