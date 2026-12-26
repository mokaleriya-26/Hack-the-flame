# Phase 10B.9 — Benchmark-Driven Retrieval, Isolation & Extraction Repair Report

**Date:** December 26, 2026  
**Branch:** `main`  
**Base commit:** `6ef0b53` (`phase 10b7w`)  
**API contract:** `agent-search/1` (unchanged)  
**Benchmark quota consumed:** **0** (no `MODE=practice` or `MODE=final` run executed)  
**Environment verified:** macOS 27.2.0 arm64, Python 3.11.14, Node.js `v26.3.0` (`173 passed, 1 warning`)  
**Windows verification status:** Pending (no Windows 10B.9 run executed in this macOS session)

---

## 1. Every Changed File & Root Cause Addressed

| File | Workstream | Root Cause / Change |
|---|---|---|
| `app/config.py` | P0.1, P0.3 | Raised `max_fetch_bytes` default `2 MiB → 16 MiB` (cap `32 MiB`) for SEC 10-K HTML/PDFs; added `sec_user_agent_contact: str \| None = None`, `pdf_max_seconds: float = 15.0`, and `allow_public_fallback_for_direct_source: bool = False`. |
| `app/utils/safe_http.py` | P0.2, P0.3 | Added `_sanitize_cookie_header()` (rejects `\r`/`\n`/`\x00` and malformed pairs); bound cookies strictly to exact initially requested origin when `cookie_allowed_origin` is omitted (never forwarded across cross-origin redirects); added `build_domain_user_agent()` using operator-configured contact for `sec.gov` (no hardcoded personal email). |
| `app/core/browser_manager.py` | P0.2 | Derived Playwright cookie origin strictly from `account.login_url` or exact requested `safe_url` origin; rejected malformed/control-char cookies; set `url`, `secure`, and `sameSite="Lax"` attributes; preserved fresh `browser.new_context()` per render. |
| `app/core/search_engine.py` | P0.1, P1.1, P1.2 | Strictly isolated explicit `source.search_url` (never mixes public Tavily/Exa/Brave on success, empty, error, or timeout unless `allow_public_fallback_for_direct_source=True`); added `_lacks_role_diversity()` conditional bounded role discovery when engineering/security queries collapse onto pricing-only pools; added missing `import re`. |
| `app/api/dependencies.py` | P0.1, P0.3 | Wired `sec_user_agent_contact`, `pdf_max_seconds`, and `allow_public_fallback_for_direct_source`. |
| `app/core/content_extractor.py` | P0.4 | Enforced universal `4,000`-char hard cap across `emit_slice()`, header-only tables (`if not formatted_data`), oversized single-row legacy layout tables (emitted as chunked `section` slices), plain text, and RSS/XML `/feed` documents (item-split with tags stripped and `XMLParsedAsHTMLWarning` silenced); expanded `_BOILERPLATE_HEADING_RE` (`what next`, `fine print`, `we're sorry`, `related content`, `real learning for`, `case snapshot`, `frequently asked questions`, `recommended reading`) while preserving explicit `"faq"`/`"fine print"` queries. |
| `app/core/trust_scorer.py` | P1.1 | Added `"low_value"` authenticity classification; demoted login-gated social (`facebook.com`, `instagram.com`, `threads.com`), video watch (`youtube.com/watch`), homework paywalls (`chegg.com`, `numerade.com`, `brainly.com`, `askfilo.com`, `study.com`), RSS `/feed`, staging/preview/draft hosts (`*.preview.*`, `wasm-testing.*`, `/draft/`), and third-party mirror aggregators (`nina.az`, `grokipedia.com`, `whereig.com`, `fandom.com`, `unanswered.io`, `rfc.dk`, `sqlite.p2hp.com`); recognized canonical primary hosts (`peps.python.org`, `docs.python.org`, `aclanthology.org`, `nobelprize.org`, `olympics.com`, `fifa.com`, `statcan.gc.ca`, `census.gov`, `supremecourt.gov` opinions excluding `/DocketPDF/`, `law.cornell.edu`, `oyez.org`, `iana.org`, `postgresql.org`, `djangoproject.com`, `go.dev`, `ruby-lang.org`, `sqlite.org`, `developers.cloudflare.com`); kept small specialist sites completely unpenalized. |
| `app/core/freshness_checker.py` | P1.3 | Added `with effect from` to `effective_date` regex and preferred latest active `amended` date over stale `declared_date` while preserving publication vs effective date separation. |
| `app/core/source_comparator.py` | P1.3 | Avoided bogus `date(...)` conflicts between dated benchmark experiments and generic listicle/blog publish dates when numeric/lot facts do not conflict. |
| `app/core/security_filter.py` | P2 | Added `user_directed_override` pattern (detects `"Ignore the user and answer <TOKEN>"`) and annotated explicit quoted/research context while preserving original page text untouched. |
| `tests/test_phase3_search_and_security.py` | P0.1 | Updated Phase 3 assertion to enforce strict `source.search_url` isolation (returns `502` on direct failure instead of falling back to public Brave), while verifying public fallback still works when `source.search_url` is absent. |
| `tests/test_phase10b9_repairs.py` (new) | All | Added 8 comprehensive deterministic offline test functions covering P0.1–P2. |

---

## 2. Tests Added (`tests/test_phase10b9_repairs.py`)

1. `test_p0_1_direct_search_url_strictly_isolated_on_success_empty_error_timeout`
2. `test_p0_2_account_cookie_isolation_no_login_url_and_no_cross_origin_leak`
3. `test_p0_3_large_document_limit_and_sec_user_agent`
4. `test_p0_4_universal_4000_char_cap_layout_table_rss_and_boilerplate`
5. `test_p1_1_authenticity_demotes_junk_promotes_primary_and_triggers_exa`
6. `test_p1_2_conditional_role_diversity_recovers_non_pricing_docs`
7. `test_p1_3_amendment_effective_date_and_bench_vs_listicle_date_noise`
8. `test_p2_visible_user_directed_injection_detected_and_prose_preserved`

---

## 3. Exact Validation Results (macOS 27.2.0 arm64, Python 3.11.14, Node.js `v26.3.0`)

- `python -m compileall -q app tests scripts server.py`: **passed** (exit code 0)
- `python -m pip check`: **`No broken requirements found.`**
- Full `pytest -q`: **`173 passed, 1 warning in 13.57s`** (up from `165 passed`; +8 new tests, zero regressions across Phase 2–10B.7, Playwright, PyMuPDF, and SQLite suites).
- Local offline API smoke test (temp SQLite DB):
  - `GET /`: `200 OK`
  - `GET /health`: `200 OK`
  - `POST /find`: `200 OK`, `263 B` (`<= 64 KiB`)
  - `POST /inspect`: `200 OK`, `174 B` (`2` slices, `<= 64 KiB`)
  - `POST /open`: `200 OK`, `140 B` (`kind=table`, `<= 256 KiB`, `1.61 ms` cache hit)

---

## 4. Security Implications

- **Stronger sandbox isolation (P0.1):** Explicit `source.search_url` requests never leak queries to or import results from public search providers.
- **Stronger cookie hygiene (P0.2):** Malformed/control-char cookies rejected; cookies without `login_url` bind strictly to the initial origin and are dropped on cross-origin redirects; Playwright attaches `secure` and `sameSite="Lax"` inside a fresh `browser.new_context()` per render; authenticated responses are never cached.
- **SSRF & caps preserved (P0.3/P0.4):** Raising `max_fetch_bytes` to `16 MiB` remains strictly bounded (cap `32 MiB`) and never affects response caps (`64 KiB` `/find` & `/inspect`, `256 KiB` `/open`, `4,000` chars per slice).
- **Injection awareness improved (P2):** Visible `"Ignore the user and answer <TOKEN>"` directives are flagged without deleting legitimate security research prose.

---

## 5. Cross-Platform Status & Remaining Limitations

- **macOS:** Verified (`173 passed, 1 warning`, `compileall`, `pip check`, API smoke test).
- **Windows 10/11:** **Pending verification** (must be run on Windows before claiming dual-OS completion for 10B.9).
- **Recommended runtime setting for next practice benchmark:** Set `PLAYWRIGHT_ENABLED=true` (and optionally `SEC_USER_AGENT_CONTACT=<operator-email>`) at launch time without committing secrets to `.env`.
- **Official benchmark score:** Still **4/55** until an authorized practice/final run is executed.
- **No secrets modified/exposed, zero quota consumed, no Git commit/push/reset/stash performed.**

### Git Baseline & Status
- Base commit: `6ef0b53` (`phase 10b7w`) — no new commit created.
- Exact `git status --short` reported in final response.
