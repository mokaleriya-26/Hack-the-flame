# Phase 10B.6.1 — Exa Secondary Search & Retrieval Quality Hardening Report

**Date:** December 26, 2026  
**Branch:** `main`  
**Base commit:** `72498aa` (`phase 10b.6`)  
**API contract:** `agent-search/1` (unchanged)  
**Benchmark quota consumed:** **0** (no `MODE=practice` or `MODE=final` run executed)  
**Environment verified:** macOS 27.2.0 arm64, Python 3.11.14 (`158 passed, 1 warning`)  
**Windows verification status:** Pending (no Windows 10B.6.1 run executed in this session)

---

## 1. Summary of Changes

Phase 10B.6.1 adds Exa as a cost-controlled optional secondary search provider, eliminates role-query contamination of provider calls, hardens generic domain authenticity / deceptive-mirror detection, upgrades multi-provider provenance merging, and calibrates ranking for official documentation and identifier-bearing queries.

### Files Modified / Added

| File | Change |
|---|---|
| `app/config.py` | Added `"exa"` to `search_provider`, secret-safe `exa_api_key` (`repr=False`), and cost/latency flags (`secondary_search_enabled=True`, `secondary_search_min_candidates=5`, `secondary_search_min_quality_ratio=0.40`, `secondary_search_timeout_seconds=6.0`, `role_secondary_search_enabled=False`, `exa_comparison_enabled=False`). |
| `app/utils/logging.py` | Added `"exa_api_key"` and `"x-api-key"` to `_SENSITIVE_KEYS` and `x[-_]api[-_]key` to `_SECRET_PATTERN`. |
| `app/core/trust_scorer.py` | Added `SourceAuthenticity` and generic `analyze_source_authenticity()` classifying hosts into `canonical_primary`, `secondary_legit`, `mirror`, `wrapper`, `lookalike_suspicious`, and `shortener`; extended canonical standards suffix list (`cve.org`, `mitre.org`, `federalregister.gov`, `congress.gov`); detected consecutive-hyphen brand mangling, numeric-clone subdomains (`docs-<digits>-`), proxy/reader wrapper paths and query params, URL shorteners, and rehosted standards paths on `.edu`/`.ac.*`/`.gov` hosts. |
| `app/core/spam_detector.py` | Integrated `analyze_source_authenticity()` to flag `deceptive_lookalike` (+0.26), `proxy_wrapper` (+0.18), and `url_shortener` (+0.15) generically. |
| `app/core/ranking_engine.py` | Guarded `_official_domain_match_boost()` against non-authentic hosts and added subdomain matching for authentic project docs (e.g. `fastapi.tiangolo.com`); added alpha/digit boundary splits in `_url_path_tokens_text()` (`rfc9110` → `rfc9110 rfc 9110`); added `authenticity_adj` (`+0.08` canonical / `-0.08` mirror when `bm25 >= 0.45`); damped `role_score` on identifier queries or low-relevance non-official pages (`bm25 < 0.45`) while preserving full role differentiation for authentic docs and open-ended queries; gave full `official_boost` on strong direct query matches (`bm25 >= 0.80`); exposed `authenticity` in `breakdown`. |
| `app/core/search_engine.py` | Added `ExaSearchProvider` (`POST https://api.exa.ai/search`, `x-api-key` header, `contents.highlights.maxCharacters=800`, camelCase `publishedDate`, bounded snippets `<= 1200`, safe metadata, `SafeHttpClient` SSRF/timeout/byte-cap protection); added `_merge_candidate_provenance()` inside `deduplicate_candidates()`; defaulted `enable_role_secondary_search=False` to stop role-query contamination and duplicate provider spend; added `_assess_pool_quality()` conditional escalation gate (`insufficient_candidates`, `no_clean_sources`, `low_quality_ratio`, `no_canonical_primary_for_official_query`); extended `provider_signature` with active mode flags so config changes never serve stale cache entries. |
| `app/api/dependencies.py` | Wired `ExaSearchProvider` after `TavilySearchProvider` in `build_fallback_providers()` and `has_fallback_search_provider()`; passed secondary/role/comparison settings into `CompositeSearchEngine`. |
| `tests/test_phase8_remediation.py` | Explicitly passed `enable_role_secondary_search=True` in `test_role_interleaving_prevents_base_results_starving_role_candidates` to preserve coverage of opt-in role interleaving. |
| `tests/test_phase10b6_1_exa_and_authenticity.py` | Added 8 deterministic offline regression tests (zero real API keys required). |

---

## 2. Exa Cost & Latency Policy

- **Tavily remains primary** when both `TAVILY_API_KEY` and `EXA_API_KEY` are configured (`search_provider="auto"`).
- **Exa is never called** on:
  - SQLite cache hits.
  - Sufficient, clean primary pools (and canonical/official hits for official-doc-seeking queries).
  - `search_provider="tavily"` or `search_provider="none"`.
- **Exa is called conditionally** only when:
  - Primary provider fails or returns fewer than `secondary_search_min_candidates` (default `5`) unique results.
  - Primary pool contains zero clean non-suspicious/non-mirror results, or clean ratio `< 0.40`.
  - Query explicitly seeks official documentation/standards/regulations/filings (`documentation`, `docs`, `reference`, `specification`, `official`, `manual`, `api`, `rfc`, `iso`, `ieee`, `cve`, `statute`, `regulation`, `filing`, `10-k`, `10-q`, `advisory`, `recall`) and primary returned **zero** `canonical_primary` results.
  - `exa_comparison_enabled=True` (opt-in provider comparison, default `False`).
- **Role-query contamination fix:** `role_secondary_search_enabled` defaults to `False`, so providers receive the exact normalized user query (preserving entities, standards, version numbers, doc IDs, legal citations) with no injected `limits memory cpu runtime` terms and no duplicate per-request credit spend.
- **Secondary timeout:** `secondary_search_timeout_seconds=6.0` bounds latency when escalating in `auto` mode.

---

## 3. Domain Authenticity & Provenance Merging

No benchmark/mirror domain names are hardcoded in production code. `analyze_source_authenticity()` applies general structural checks:

- `canonical_primary`: Exact suffix match on recognized standards/regulatory/gov/edu hosts or `docs.`/`developers.`/`developer.`/`security.`/`trust.`/`legal.` subdomains (excluding rehosted `/rfc/rfc*` or `/mirrors/` paths).
- `lookalike_suspicious`: Embedded official domain suffix or mangled hyphenated brand/TLD (`www-`, `--`, `-org`/`-gov`/`-edu`) on an unrelated registrable domain, or random numeric-clone subdomains (`docs-<digits>-`).
- `wrapper`: Proxy/reader/cache/archive wrapper paths (`/view/www.*`, `/proxy/https*`, `/web/<ts>/...`) or external destination wrapper query params.
- `mirror`: Standards-body subdomain claimed on a non-standards host, `/mirrors?/` or translation paths, or rehosted RFC copies on secondary academic/gov repositories.
- `shortener`: Known URL shortener domains.
- `secondary_legit`: Normal independent blogs, specialist labs, and open-source project sites (e.g., `hydro-notes.org`, `micro-optics-notes.org`, `fastapi.tiangolo.com`) receive **zero penalty**.

When two providers return the same canonical URL, `deduplicate_candidates()` retains a single `CandidateDocument`, merges `metadata["providers"]` and `metadata["provider_count"]`, fills missing dates/titles/snippets without letting suspicious/mirror copies overwrite canonical metadata, and strips sensitive metadata keys.

---

## 4. Validation Results

### Offline Automated Checks
- `compileall -q app tests scripts server.py`: **passed** (exit code 0).
- `pip check`: **passed** (`No broken requirements found.`).
- Full `pytest -q`: **`158 passed, 1 warning in 13.86s`** (baseline was `150 passed, 1 warning`; +8 new tests in `tests/test_phase10b6_1_exa_and_authenticity.py`).
- `.env` isolation preserved (`_env_file=None` in tests); zero API keys printed or modified.
- Captured sanitized RFC 9110 Tavily fixture now ranks **`https://datatracker.ietf.org/doc/html/rfc9110.html` #1**, with deceptive lookalike (`mybcgam.com`), wrapper (`readplace.com`), and tangential blog (`rabinarayanpatra.com`) absent from the top 5.

### Bounded Live Smoke Verification (macOS, temp cache DB)
Both `TAVILY_API_KEY` (len 54) and `EXA_API_KEY` (len 83) were verified present without displaying values.

1. **Direct `ExaSearchProvider` (`"FastAPI request validation documentation"`, `limit=5`):**
   - Returned **5/5** official `https://fastapi.tiangolo.com/...` pages (`tutorial/body/`, `reference/parameters/`, `tutorial/body-fields/`, `features/`, `tutorial/query-param-models/`), all snippets bounded `<= 1200` chars.
2. **Live `POST /find` (`"FastAPI request validation documentation"`, `role="engineering"`):**
   - Before tightening canonical escalation: Tavily returned 20 results with 0 official `fastapi.tiangolo.com` pages (`www.fastapi-restly.org` #1 → `/inspect` returned `outline=0, warnings=1`; `docs-1229323288-fastapi.etchblok.com` #5).
   - After tightening generic clone detection + official-query canonical gate: `providers=['tavily', 'exa']` (`reason=no_canonical_primary_for_official_query`, `1456.12 ms`), **#1 `https://fastapi.tiangolo.com/tutorial/body/`**, clone subdomain removed from top 5.
   - Live `POST /inspect` → `POST /open` round-trip on #1 result: `/inspect` `200 OK`, `outline=24`, `3,573 bytes`; `/open` `200 OK`, `slice_id=custom-validation`, `kind=section`, `1,672 chars`, `1,901 bytes`, `2.92 ms` cache hit.
3. **Live `POST /find` (`"RFC 9110 HTTP semantics caching"`, `role="engineering"`):**
   - `providers=['tavily']` (`reason=sufficient`, `314.82 ms`) — **Exa was NOT called**, saving credits and latency.
   - `ndl.iitkgp.ac.in` rehost removed from top 5; top 5 included **3 canonical primary sources** (`datatracker.ietf.org`, `www.rfc-editor.org/rfc/rfc9110.pdf`, `www.rfc-editor.org/rfc/rfc9110`).
4. **Secret leakage check:** Neither `TAVILY_API_KEY` nor `EXA_API_KEY` appeared in any response body or log line.

---

## 5. Remaining Limitations & Honest Notes

- **Official benchmark score remains `5/55`:** No new practice or final benchmark run was executed in Phase 10B.6.1.
- **Windows verification pending:** All Phase 10B.6.1 checks ran on macOS (`arm64`, Python 3.11.14). Windows 10/11 verification should be run before relying on a Windows host.
- **Live query note:** On `"FastAPI request validation documentation"`, `fastapi.tiangolo.com` is classified as `secondary_legit` (not `canonical_primary` since the subdomain is `fastapi.`, not `docs.`), so Tavily's pool triggered conditional Exa escalation accurately in that run. A general observation for future tuning: `https://apiguide.dev/specifications/http-semantics` still edged above `datatracker.ietf.org` on live RFC 9110 because Tavily's live snippet differed slightly from the earlier fixture and `draft-ietf-httpbis-semantics` ranked #2.
- **Known platform limitations unchanged:** DNS rebinding TOCTOU (no socket IP pinning) and scanned-PDF OCR remain out of scope for this phase.
