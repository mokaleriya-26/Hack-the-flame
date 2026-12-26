# Phase 10B.6W — Windows 10/11 Ranking Calibration Verification Report

## 1. Final Status

**`PASSED WITH KNOWN LIMITATIONS`**

Phase 10B.6 (Live Search Ranking Diagnosis & Calibration) passed complete offline and localhost verification on Windows 10/11 (`main` @ `b86fb3b phase 10B.6`):

- **`150 passed, 1 warning in 47.63s`** (exact parity with the macOS `150` baseline; `0` failed, `0` skipped).
- **`tests\test_phase10b6_ranking_calibration.py`:** **`6 passed, 1 warning in 0.17s`**.
- **`tests\test_phase10b2_slice_optimization.py`, `test_phase10b3_security_false_positives.py`, `test_phase10b4_legal_and_pdf.py`, `test_phase10b5_search_authority.py`:** **`28 passed, 1 warning in 2.92s`**.
- `compileall -q app tests scripts server.py`: **exit `0`**; `pip check`: **`No broken requirements found.`**
- Sanitized Tavily fixture verified (`#1` `ietf.lantern.io/rfcs/rfc-9110.html`, `rabinarayanpatra.com/...rfc-10008` outside top 10, `datatracker.ietf.org` at `#6`, `www.rfc-editor.org` at `#10`), diagnostics secret-free, zero hardcoded RFC rules in executable code.
- Local API, contract, caps, and SSRF smoke tests all passed.
- Rated `PASSED WITH KNOWN LIMITATIONS` because no `.env` provider keys exist on this Windows host (live Tavily/Exa API calls were not made), `M .env.example` was already present in the starting working tree (left untouched), and inherited Phase 10B.6 limitations (Tavily `basic` pool variance) remain.

---

## 2. Windows Environment Details

| Item | Value |
| --- | --- |
| **Date** | `2026-12-26` |
| **OS / Architecture** | `Microsoft Windows NT 10.0.26300.0` (`AMD64`) |
| **Python (`.venv`)** | `.\.venv\Scripts\python.exe` — `Python 3.11.9` |
| **Node.js** | `v22.17.1` |
| **PyMuPDF** | `1.28.2` |
| **Playwright** | `1.66.1` |
| **Chromium availability** | `chromium_dir_exists: True` (`%LOCALAPPDATA%\ms-playwright\chromium-*`) |
| **`.env` present** | `DOTENV_EXISTS=False` |
| **`TAVILY_API_KEY`** | `NOT_CONFIGURED` |
| **`EXA_API_KEY`** | `NOT_CONFIGURED` |

---

## 3. Starting Git Commit & Status

- **Branch:** `main`
- **HEAD commit:** `b86fb3b` (`phase 10B.6`, directly on top of `487ff9f` `phase 10b` which added `PHASE_10B_5W_WINDOWS_VERIFICATION_REPORT.md`; `0313b78` `phase 10B.5`).
  - *Note on baseline discrepancy:* The verification prompt cited `487ff9f` as the implementation commit; actual `git show --stat` confirmed **`b86fb3b`** holds all 6 Phase 10B.6 implementation files (`ranking_engine.py`, `find_service.py`, `query_processor.py`, `test_phase10b6_ranking_calibration.py`, `tavily_rfc9110_sanitized.json`, `PHASE_10B_6_LIVE_RANKING_CALIBRATION_REPORT.md`), while `487ff9f` holds only the Phase 10B.5W Windows report.
- **Starting `git status --short`:** ` M .env.example` (1-line pre-existing uncommitted modification; left completely untouched and not read for secret safety).
- **Expected Phase 10B.6 files verified present:**
  - `app/core/ranking_engine.py` (`True`)
  - `app/services/find_service.py` (`True`)
  - `app/core/query_processor.py` (`True`)
  - `tests/test_phase10b6_ranking_calibration.py` (`True`)
  - `tests/fixtures/tavily_rfc9110_sanitized.json` (`True`)
  - `docs/PHASE_10B_6_LIVE_RANKING_CALIBRATION_REPORT.md` (`True`)

---

## 4. Static Checks

```powershell
.\.venv\Scripts\python.exe -m compileall -q app tests scripts server.py   # exit 0
.\.venv\Scripts\python.exe -m pip check                                    # exit 0: No broken requirements found.
```

---

## 5. Phase 10B.6 Targeted Test Results

```powershell
.\.venv\Scripts\python.exe -m pytest tests\test_phase10b6_ranking_calibration.py -v
# -> 6 passed, 1 warning in 0.17s (exit 0)
```

All 6 tests passed:
1. `test_captured_tavily_fixture_fixes_role_hijack_and_exposes_diagnostics` — PASSED (fixture load, RFC 9110 `#1`, RFC 10008 blog outside top 5, `datatracker.ietf.org` in top 10, `title_topic` in diagnostics breakdown, no `api_key`, determinism across repeated calls).
2. `test_primary_standard_beats_seo_blog_and_irrelevant_authority_does_not_win` — PASSED (primary W3C spec beats SEO listicle and irrelevant `.gov` agriculture page).
3. `test_government_regulation_research_paper_and_small_specialist` — PASSED (gov regulation beats summary; small independent lab `pump-604` beats buzzword `pump-999` blog via generic numeric-ID mismatch damping).
4. `test_independent_corroboration_vs_mirror_and_no_unnecessary_fallback` — PASSED (`independent_clusters == 2`, mirror flagged in `copied_urls`, zero fallback call when primary returns `6 >= 5` unique candidates).
5. `test_empty_and_malformed_candidates_handled_safely` — PASSED (empty corpus, blank title/snippet, invalid date `"not-a-date"` → `date=None`, `trust` in `[0, 1]`).
6. `test_all_11_role_profiles_expand_and_differentiate_same_vendor_query` — PASSED (all 11 roles expand `>= 5` terms; `engineering`, `security`, `investor`, and `student` each pick a distinct top URL on `"Kestrel Cloud"`).

---

## 6. Phase 10B.2–10B.5 Regression Results

```powershell
.\.venv\Scripts\python.exe -m pytest tests\test_phase10b2_slice_optimization.py tests\test_phase10b3_security_false_positives.py tests\test_phase10b4_legal_and_pdf.py tests\test_phase10b5_search_authority.py -v
# -> 28 passed, 1 warning in 2.92s (exit 0)
```
All 28 tests covering slice hard limits, table row chunking, hidden prompt-injection stripping, benign collapsed UI handling, legal holding ranking, borderless PDF tables, PDF partial warnings, spam/mirror detection, freshness edge cases, and provider fallback passed.

---

## 7. Full Test Suite Results

```powershell
.\.venv\Scripts\python.exe -m pytest -q
# -> 150 passed, 1 warning in 47.63s (exit 0)
```
- **Passed:** `150` (exact parity with macOS `150` baseline)
- **Failed:** `0`
- **Skipped:** `0`
- **Warnings:** `1` (pre-existing `StarletteDeprecationWarning`)
- **Runtime:** `47.63s` (vs. macOS `14.42s`)
- *Informational Windows socket note:* During `test_phase9_real_browser.py`'s intentional `0.8s` timeout test against the `/slow` local fixture, Python's `ThreadingHTTPServer` printed a caught `ConnectionAbortedError: [WinError 10053]` traceback on its daemon handler thread after Chromium closed the socket; the test and entire suite passed cleanly.

---

## 8. Ranking Fixture Verification (Offline — Not Live Tavily)

Direct replay of `tests/fixtures/tavily_rfc9110_sanitized.json` (`raw_base=18`, `raw_role=15`, `deduped=25`) through `SmartQueryProcessor`, `BM25RankingEngine(reference_date=date(2026, 12, 26))`, and `format_ranking_diagnostics()`:

```text
DIAG_KEYS: ['breakdown', 'date', 'fallback_used', 'query', 'rank', 'raw_count', 'role', 'score', 'url']
 # 1 score=0.8207 bm25=1.000 role=0.438 tt=0.140 trust=0.650 url=https://ietf.lantern.io/rfcs/rfc-9110.html
 # 2 score=0.7170 bm25=0.863 role=0.170 tt=0.140 trust=0.710 url=https://apiguide.dev/specifications/http-semantics
 # 3 score=0.6823 bm25=0.887 role=0.000 tt=0.140 trust=0.710 url=https://www.bk99.de/en/blog/2022/rfc-9110
 # 4 score=0.6742 bm25=0.944 role=0.000 tt=0.140 trust=0.590 url=https://readplace.com/view/www.rfc-editor.org/rfc/rfc9110%23section-5.3
 # 5 score=0.6674 bm25=0.912 role=0.000 tt=0.140 trust=0.590 url=https://redtiger-www-rfc--editor-org.mybcgam.com/rfc/rfc9110.pdf
 # 6 score=0.6552 bm25=0.650 role=0.000 tt=0.140 trust=0.940 url=https://datatracker.ietf.org/doc/html/rfc9110.html
 # 7 score=0.6514 bm25=0.835 role=0.000 tt=0.140 trust=0.650 url=https://rfc-explained.com/en/9110
 # 8 score=0.6509 bm25=0.834 role=0.000 tt=0.140 trust=0.650 url=https://rfc-explained.com/de/9110
 # 9 score=0.6376 bm25=0.679 role=0.000 tt=0.140 trust=0.820 url=https://datatracker.ietf.org/doc/draft-ietf-httpbis-semantics
 #10 score=0.6300 bm25=0.691 role=0.000 tt=0.140 trust=0.750 url=https://www.rfc-editor.org/rfc/rfc9110.html
```

- `rabinarayanpatra.com/blogs/http-query-method-rfc-10008` is **completely outside top 10**.
- `DIAGNOSTICS_SECRET_CHECK: PASS` (zero secret/credential keys or tokens in JSON output).
- **No hardcoded RFC rules:** Executable code checks generic `query_num_ids = [t for t in query_terms if t.isdigit() and len(t) >= 3]`. The only occurrence of `10008`/`RFC 9110` in `app/core/ranking_engine.py` is inside explanatory comments at lines 360 and 370 (zero domain boosts, allowlists, or blocklists).

---

## 9. API Contract & Security Smoke Tests (Localhost Only)

```text
GET /: 200
GET /health: 200 agent-search/1 ready_requires_source_or_provider
GET /docs: 200
POST /find (no provider): 501 unsupported
SSRF blocking (127.0.0.1/localhost/metadata): PASS (403 blocked)
API contract & caps: PASS (/find=288B, /inspect=98B, /open=106B, trust=0.54, why_len=174)
SMOKE_COMPLETE
```

Verified:
- `agent-search/1` schemas unchanged; `/find` keys strictly `{"results"}` (no `diagnostics` exposed publicly); each result keys strictly `{"url", "title", "date", "trust", "why"}`.
- Caps intact (`/find <= 64 KiB`, `/inspect <= 64 KiB`, `/open <= 256 KiB`, max `10` results, `trust` in `[0, 1]`, `why <= 300`).
- SSRF blocking (`127.0.0.1`, `localhost`, `169.254.169.254`) returned `403 blocked`.
- Credential/cookie redaction & isolation verified inside the `150/150` suite.

---

## 10. Cross-Platform Differences (Windows vs. macOS)

1. **Test runtime:** `47.63s` on Windows vs. `14.42s` on macOS (same `150 passed, 1 warning`).
2. **Expected socket abort noise:** Windows `ThreadingHTTPServer` printed `ConnectionAbortedError: [WinError 10053]` when Chromium aborted the `/slow` timeout fixture; harmless, test passed.
3. **Provider keys:** Neither `TAVILY_API_KEY` nor `EXA_API_KEY` is configured on this Windows host (`.env` absent), so live search tests were not run here (macOS report captured live Tavily tests).

---

## 11. Exa Integration Architecture Findings (Read-Only — Phase 10B.6.1 Input)

Inspected `app/core/search_engine.py`, `app/api/dependencies.py`, and `app/config.py`:

1. **Where Tavily lives:** `TavilySearchProvider` in `app/core/search_engine.py` (lines 405–437); registered in `app/api/dependencies.py:build_fallback_providers()` (lines 35–54) and `has_fallback_search_provider()` (lines 57–65); configured via `tavily_api_key` and `search_provider: Literal["auto", "none", "generic_json", "brave", "tavily"]` in `app/config.py`.
2. **Candidate normalization:** `_parse_json_candidates()` extracts `results`/`items`/`data`/`hits`/`pages`/`documents` (or Brave's `web.results`) into `CandidateDocument`. *Exa note:* Exa uses camelCase `publishedDate` and `highlights` / `text` / `summary`, so `ExaSearchProvider` should include a small dedicated mapper into `CandidateDocument` rather than relying on `_parse_json_candidates()` alone.
3. **Merging multiple providers:** `CompositeSearchEngine.search()` loops over `providers`, appends into `collected`, and calls `deduplicate_candidates(collected, limit=cap)` (stripping fragments, canonicalizing URLs, removing `content_fingerprint` duplicates).
4. **Second independent provider support:** **Yes, natively** via the `SearchProvider` protocol (`name: str`, `async def search(query, *, limit, account=None) -> list[CandidateDocument]`).
5. **Provider-specific metadata:** Stored in `CandidateDocument.origin` and `CandidateDocument.metadata: dict[str, Any]`. *Gap:* `deduplicate_candidates()` currently keeps the first occurrence on canonical URL collision without merging secondary-provider provenance into `metadata`.
6. **Zero schema change:** **Yes** — `ExaSearchProvider` fits entirely behind `SearchProvider` with zero changes to `POST /find` request/response schemas (`agent-search/1`).
7. **Failures & timeouts:** `_run_provider()` catches `UnsafeURLError`, `TooManyRedirectsError`, `ResponseTooLargeError`, `httpx.TimeoutException`, and generic exceptions per provider (logging class name only, never secrets), falling through to the next provider and returning `502 internal` only when *all* providers fail.
8. **Avoiding duplicate calls:** `SQLiteSearchCache` caches `/find` results by `(normalized_query, role, max_age_days, source_search_url, provider_signature)` (bypassed only when `account is not None`), and `min_candidates_before_stop=5` stops querying later providers once 5 unique candidates exist.
9. **Phase 10B.6.1 recommendations (avoiding unnecessary paid/credit calls):**
   - Add `exa_api_key: str | None = Field(default=None, repr=False)` + `"exa"` in `Settings.search_provider` + log redaction entry in `app/utils/logging.py`.
   - Use `SafeHttpClient.post_json("https://api.exa.ai/search", ..., headers={"x-api-key": ...})` with lightweight snippet/highlight options (avoid expensive full-page `contents.text` extraction by default).
   - Keep Exa strictly optional and ordered as a fallback after `source.search_url` and Tavily (or selectable via `SEARCH_PROVIDER=exa`) so cache hits and `>= 5`-candidate primary responses make **0** Exa calls.
   - Consider bounding/gating the dual-pass `role_query` call for paid providers so uncached `/find` spends 1 credit per provider unless role expansion is genuinely needed.

---

## 12. Remaining Limitations & Exact Failures

- **Test failures:** **NONE** (`0`).
- **Limitations:**
  1. Live Tavily/Exa API calls were not run on Windows (no `.env` present; forbidden in this verification phase).
  2. Inherited from Phase 10B.6 macOS report: Tavily `search_depth="basic"` + injected role keywords can skew open-ended documentation/historical queries away from official docs/Wikipedia; proxy mirrors (e.g., `mybcgam.com`) can appear in raw pools.
  3. Multi-hop retrieval and answer synthesis remain deferred to Phase 10B.7.
  4. `deduplicate_candidates()` does not yet merge provenance metadata when two providers return the same canonical URL.

---

## 13. Strict Compliance Confirmations

- **`.env` untouched:** **YES** (`DOTENV_EXISTS=False`; never created or modified).
- **Pre-existing `M .env.example` untouched:** **YES**.
- **No API keys printed:** **YES**.
- **Benchmark quota consumed:** **ZERO** (no `MODE=practice`, no `MODE=final`, no submission).
- **No live Tavily/Exa API calls made:** **YES**.
- **No application code modified:** **YES**.
- **No dependencies installed/upgraded:** **YES**.
- **No Git history changes (commit/push/reset/pull/stash/discard):** **YES**.
- **Phase 10B.6.1 / 10B.7 started:** **NO** (stopped after generating this report).
