# Phase 6 — Technical Audit (`agent-search/1`)

**Date:** 2026-12-26  
**Project:** Hack the Flame 2.0 — AI Agent Search Engine (`Hack-the-flame/`)  
**Baseline:** Phase 5 Practice Run (`2 / 8` passed, 25%, median `1,787` tokens, `~11s`, `0` HTTP errors, `0` timeouts)

---

## 1. Existing Architecture

The repository is a clean, backend-only FastAPI application targeting `agent-search/1`:

- **Entry & App Factory:** `server.py`, `app/main.py`, `app/config.py`
- **API Contract & Routes:**
  - `app/api/schemas/contract.py` (`FindRequest/Response`, `InspectRequest/Response`, `OpenRequest/Response`, `WarningItem`, `ErrorResponse`, `AccountCredentials`, `HealthResponse`)
  - `app/api/schemas/internal.py` (`SourceMetadata`, `PageOutline`, `ExtractedContent`)
  - `app/api/routes/{find,inspect,open}.py`
  - `app/api/dependencies.py`
- **Services:**
  - `app/services/find_service.py` — Query processing → SQLite cache (bypassed when `account` is present) → `CompositeSearchEngine` → `BM25RankingEngine` → 64 KiB cap
  - `app/services/inspect_service.py` — `SafeWebpageFetcher` → `StructuredContentExtractor` → slice cache (unauthenticated, non-login only) → `PromptInjectionFilter` → 64 KiB cap
  - `app/services/open_service.py` — slice cache hit or fetch+extract → `PromptInjectionFilter` → `DefaultFreshnessChecker` → `DefaultEvidenceVerifier` → 256 KiB cap
  - `app/services/exceptions.py`
- **Core Modules (`app/core/`):**
  - `query_processor.py` — `SmartQueryProcessor` (phrases, entities, years/ISO dates, role expansion)
  - `search_engine.py` — `DirectSearchUrlProvider`, `ConfigurableJsonSearchProvider`, `BraveSearchProvider`, `TavilySearchProvider`, `CompositeSearchEngine`, `deduplicate_candidates`
  - `ranking_engine.py` — `BM25Scorer`, `BM25RankingEngine` (BM25 + role + trust + freshness + quality + phrase − spam)
  - `trust_scorer.py` — `TrustScorer`
  - `freshness_checker.py` — `extract_iso_date`, `DefaultFreshnessChecker`
  - `spam_detector.py` — `SpamDetector`
  - `content_extractor.py` — `StructuredContentExtractor` (HTML/PDF/text slicing, tables, charts, hidden-HTML injection stripping, pagination detection)
  - `evidence_verifier.py` — `DefaultEvidenceVerifier`
  - `security_filter.py` — `PromptInjectionFilter`, `detect_injection_labels`, `is_hidden_html_style`
  - `webpage_fetcher.py` — `SafeWebpageFetcher`, `detect_login_wall`, `detect_js_shell`
  - `browser_manager.py` — optional `PlaywrightBrowserManager`
- **Utilities (`app/utils/`):**
  - `url_utils.py` — `is_valid_http_url`, `resolve_candidate_url`, `extract_domain`, `url_origin`, `normalize_url`, `content_fingerprint`
  - `safe_http.py` — `SafeHttpClient` (SSRF protection, DNS validation, manual redirect revalidation, byte caps, `certifi` TLS, origin-scoped cookies)
  - `cache.py` — `SQLiteSearchCache`
  - `page_cache.py` — `SQLitePageCache`
  - `limits.py` — `ENDPOINT_BYTE_LIMITS`, `json_byte_size`, `fits_byte_limit`, `estimate_tokens`
  - `logging.py` — UTF-8 logger with `_RedactingFilter`
- **Existing Tests:** 8 test modules covering config, health, schemas, endpoints, Phase 2 API, Phase 3 query/ranking/search/security, and Phase 4 inspect/open.
- **Note on local environment audited:** On this Windows machine, global Python `3.11.9` has `uvicorn`, `dotenv`, `httpx`, `bs4`, `certifi` installed, while `fastapi`, `pydantic`, `pydantic-settings`, `pytest`, `lxml`, `fitz` (PyMuPDF), `playwright`, and `rank-bm25` are not yet installed in `.venv` (no `.venv/` directory exists yet in `Hack-the-flame/`).

---

## 2. Identified Root Causes (Code-Backed)

### A. `/inspect` and `/open` Extraction & Outline Ranking (`A2-05`, `B3-1`, `B6-1`, `B9-2`)
1. **Unweighted outline scorer (`app/core/content_extractor.py:_query_relevance_score`):**
   - Uses only binary token-set overlap (`2.5 * title_hits + 1.0 * body_hits`).
   - No IDF weighting, no BM25 term weighting, no exact-phrase bonus, no query-conditioned numerical/structured evidence boost, and no boilerplate heading demotion.
   - Directly explains why `B9-2` surfaced `article-sources-heading`, `workers`, and `why-does-it-matter-for-workers`, and why `B6-1` missed measured benchmark tables/results slices.
2. **Dropped HTML structures (`app/core/content_extractor.py:_extract_html`):**
   - Only extracts `h1–h6`, `table`, `figure`/`canvas`/`svg`, and `p`/`li`/`blockquote`/`pre`.
   - Does **not** extract `<dl>/<dt>/<dd>`, `<details>/<summary>`, non-chart `<figure>/<figcaption>`, or `<div>`-based content cards / reviews / forum replies / product notices once *any* `<p>` or heading exists on the page (the `if not slices:` fallback never triggers).
   - Directly risks dropping structured recall fields (`B3-1`), legal metadata (`A2-05`), and div-wrapped forum replies (`B4-1`).
3. **No provenance distinction between official notices, user reviews, and forum replies:**
   - Reviews/comments mentioning a recall are emitted identically to official manufacturer notices.
4. **No paragraph-boundary splitting of very long sections or header-preserving splitting of large tables:**
   - Legal opinions (`A2-05`) and long benchmark writeups (`B6-1`) can collapse into single oversized slices where the deciding sentence or table metrics are buried or truncated.
5. **Order-dependent duplicate slice IDs (`_make_unique_slice_id`):**
   - Uses `len(used)` in hash suffix and sequential `-2`, `-3`, so IDs can drift if surrounding page chrome changes.
6. **Duplicate extraction in `InspectService.inspect`:**
   - Calls `self.extractor.extract_all(page)` once to populate `page_cache` and then `self.extractor.build_outline(page, query)`, which parses the entire HTML/PDF a second time.
7. **Wire-contract constraint to preserve:**
   - `SliceKind` in `app/api/schemas/contract.py` is strictly `"section" | "table" | "chart"`. Finer semantic types (notice, review, forum reply, legal holding, list, definition list) must be conveyed in slice `title` / provenance headers, **not** by changing the wire literal.

### B. URL Normalization & `/find` Ranking (`B6-1`, `B9-1`, `B9-2`)
1. **Fragment URLs leaked in `/find` responses (`app/core/search_engine.py:deduplicate_candidates`):**
   - `normalize_url()` strips `#fragment`, **but** `deduplicate_candidates()` leaves `item.url = resolved` untouched.
   - Directly caused `B9-2` to return `...pricing#sp34003e55` and `...security-model#step-1-disallow-timers-and-multi-threading`.
2. **Role-expanded discovery budget starved (`app/core/search_engine.py:CompositeSearchEngine.search`):**
   - Runs `base_query` with full `limit=cap` first, and only runs `role_query` for `max(5, cap - len(collected))`. When Tavily returns 20 results for `base_query`, `role_query` is skipped or heavily starved.
3. **Missing entity-to-domain authority signal (`app/core/ranking_engine.py` / `app/core/trust_scorer.py`):**
   - No boost when a query names a product/organization (e.g., `"Cloudflare"`) and a candidate lives on that entity's official domain or docs subdomain (`developers.cloudflare.com`, `docs.cloudflare.com`).
   - Allowed third-party aggregator `fast.io` to beat official `developers.cloudflare.com` in `B9-2`.
4. **Role taxonomy overlap & exact-word-only matching (`app/core/query_processor.py`, `app/core/ranking_engine.py`):**
   - `"permit"` appeared in both the festival planner and local official profiles, reducing persona separation (`B9-1`).
   - `_role_relevance_score()` uses strict `\bword\b` regex, missing plurals/inflections (`permits`, `regulations`, `inspections`, `deployed`, `emergencies`).
5. **Empirical evidence vs. SEO listicles (`app/core/trust_scorer.py`, `app/core/spam_detector.py`):**
   - Needs stronger detection of measured experiments (numerical measurements + units, methodology, workload, hardware, duration, test conclusions) and stronger penalties for generic SEO comparison listicles (`"compared by experts"`, `"alternatives to"`, `"pros and cons"`, `"\d+ best"`, `"ultimate guide"`, `"ranked"`).

### C. Authentication, Login Walls, Pagination & Playwright (`B4-1`)
1. **No form-based login flow (`app/core/webpage_fetcher.py`):**
   - Only forwards `account.cookie`. Completely ignores `account.login_url`, `account.username`, and `account.password` when cookie is absent, expired, or returns a `200 OK` login wall.
2. **Fragile login-wall detection (`detect_login_wall`):**
   - Fails to detect login walls on larger pages (`visible_text >= 1200–1500` chars) where thread replies are gated, and does not inspect post-redirect URLs (`/login`, `/signin`, `/auth`).
3. **Pagination only warns, never follows (`app/core/content_extractor.py`):**
   - Detects `rel="next"` / `.pagination` and emits `partial`, but never fetches subsequent thread/reply pages.
4. **Playwright SSRF gap (`app/core/browser_manager.py`):**
   - Validates only initial and final URLs, without intercepting subresource/redirect requests via `page.route()` to block private/loopback/metadata IPs.
   - Cannot receive session cookies obtained via form login.
5. **Log redaction coverage (`app/utils/logging.py`):**
   - `_SECRET_PATTERN` should also scrub `set-cookie`, `csrf_token`, `session_id`, `sid`, and `secret` assignments.

### D. Cross-Platform, Packaging & Stale Docs
1. `requirements.txt` omits explicit `certifi` (imported directly by `app/utils/safe_http.py`).
2. `pyproject.toml` puts `beautifulsoup4` in `[optional-dependencies].parsing` even though core modules import it unconditionally.
3. OpenAPI route docstrings (`app/api/routes/{find,inspect,open}.py`) and `README.md` still contain stale Phase 2 placeholder notes (`501`).

### E. Duplicate / Fragile Logic Found
- `InspectService.inspect` executes `extract_all()` twice per uncached inspection.
- `_dedupe_warnings()` is duplicated verbatim in `inspect_service.py` and `open_service.py`.
- `scripts/run-benchmark.sh` and `benchmarks/run-benchmark.sh` are both present (preserve both for compatibility).

---

## 3. Existing Functionality That Must Be Preserved

- Official `agent-search/1` contract schemas, field limits, status codes, `redirect_slashes=False`, byte caps (`64 KiB` / `64 KiB` / `256 KiB`).
- Prompt-injection stripping for hidden HTML/comments and warning-without-deletion for visible directives (**B3-5 PASS**).
- Freshness date parsing, no fabricated dates, historical-query grace, metadata-vs-text contradiction warnings, and `Last-Modified` superseding guard (**H-FV-01 PASS**).
- SSRF protection (`validate_public_url`, DNS check, manual redirect validation, origin-scoped cookies).
- Cache bypass for authenticated (`account is not None`) and login-gated responses.
- Optional Playwright & PyMuPDF (never required for base installation).
- Cross-platform `pathlib` paths, `certifi` TLS context, Windows `.bat` and macOS `.sh` scripts.
- Zero hardcoded benchmark task IDs, answers, or challenge URLs.

---

## 4. Files to Modify / Create

### Modified
- `app/utils/url_utils.py` — `strip_fragment()`, refined tracking param list & canonicalization
- `app/utils/logging.py` — expanded secret/CSRF/session redaction patterns
- `app/config.py` — optional pagination cap setting (`max_pagination_pages`)
- `app/core/query_processor.py` — cleaner non-overlapping role profiles, expanded empirical/legal/recall awareness, entity extraction helper
- `app/core/search_engine.py` — strip fragments on returned candidate URLs, balanced `base_query` + `role_query` candidate budgeting
- `app/core/trust_scorer.py` — stronger primary-source/empirical evidence indicators, balanced official-source calibration
- `app/core/spam_detector.py` — SEO listicle/comparison fluff penalties without punishing real measured posts
- `app/core/freshness_checker.py` — distinguish publication, updated, effective, announced, future, and superseded date cues (preserving all existing behavior)
- `app/core/ranking_engine.py` — entity-to-domain authority boost, stemmed/plural-aware role matching, calibrated role weighting, honest `why` explanations
- `app/core/content_extractor.py` — BM25/IDF/phrase/evidence-density outline ranking, boilerplate heading demotion, `<dl>/<dt>/<dd>`, `<details>/<summary>`, div-based cards/reviews/forum replies/notices, table header preservation & chunking, paragraph-boundary splitting for long sections, deterministic content-based slice IDs, multi-page reply extraction
- `app/core/webpage_fetcher.py` — enhanced login-wall detection, safe origin-scoped CSRF-aware form login flow, bounded same-origin loop-safe pagination following, cookie passthrough to Playwright
- `app/core/browser_manager.py` — SSRF route interception in Playwright, optional post-login session cookie support
- `app/core/evidence_verifier.py` — richer legal/recall/benchmark sentence scoring (BM25/structured cues)
- `app/services/inspect_service.py` — avoid double `extract_all()` call; use canonicalized slice cache key
- `app/services/open_service.py` — share warning deduplication helper
- `app/api/dependencies.py` — wire `max_pagination_pages` setting
- `app/api/routes/{find,inspect,open}.py` — update stale Phase 2 OpenAPI descriptions
- `requirements.txt` & `pyproject.toml` — add `certifi` explicitly and move `beautifulsoup4` to core dependencies
- `README.md` — update status, test count, and optional extras setup instructions

### Created
- `PHASE_6_AUDIT.md` (this document)
- `tests/test_phase6_regressions.py` — comprehensive offline regression suite covering all 10 required test areas with synthetic fixtures
- `PHASE_6_IMPLEMENTATION_REPORT.md` — final report with root causes, edits, exact test results, check-mode results, and platform verification status

---

## 5. Missing Dependencies

- `certifi` should be explicitly listed in `requirements.txt` and `pyproject.toml`.
- Optional (not required for base install): `pymupdf` (PDFs), `playwright` (JS-only SPAs), `lxml` (faster HTML parsing).
- Local workspace needs `.venv` created and `requirements.txt` installed to run `pytest` and `MODE=check`.

---

## 6. Implementation Plan & Execution Order

1. **Stage 1 (Done):** Repository audit and `PHASE_6_AUDIT.md`.
2. **Stage 2:** URL normalization (`strip_fragment`), `/find` role-query budgeting, entity-to-domain authority, role stemming & separation, empirical/listicle scoring, freshness date-type refinements.
3. **Stage 3 & 4:** Upgrade `StructuredContentExtractor` (BM25+IDF+evidence outline ranking, boilerplate demotion, `<dl>`/`<details>`/div cards/reviews/forum replies/notices, table header preservation & chunking, legal paragraph splitting, deterministic slice IDs), eliminate double extraction in `InspectService`, refine `DefaultEvidenceVerifier`.
4. **Stage 5 & 6:** Implement safe CSRF-aware form login, improved login-wall detection, bounded same-origin loop-safe pagination following with reply deduplication, Playwright SSRF route guard & cookie passthrough, stronger log redaction.
5. **Stage 7:** Add `tests/test_phase6_regressions.py` covering Tests 1–10 with synthetic fixtures (legal, recall vs review, empirical vs listicle, 3-role retrieval, official docs, auth, pagination, prompt injection, freshness, API contract).
6. **Stage 8:** Update deps/docs, run full pytest suite, check `/`, `/health`, `/docs`, verify scripts, run `MODE=check` (never `MODE=practice` or `MODE=final`), and write `PHASE_6_IMPLEMENTATION_REPORT.md`.

---

## 7. Potential Regression Risks & Mitigations

| Risk | Mitigation |
| --- | --- |
| Breaking `B3-5` prompt-injection safety | Keep hidden HTML/comment stripping intact; add multi-vector injection tests (comments, hidden divs, reviews, replies, paragraphs). |
| Breaking `H-FV-01` freshness scoring | Keep existing `extract_iso_date` precedence & `Last-Modified` superseding guard; run all Phase 3 freshness tests + new Phase 6 date-type tests. |
| Over-boosting official domains on irrelevant queries | Gate entity-domain boost on `has_query_match` (BM25 > 0) and keep magnitude moderate relative to relevance + role. |
| Credential leakage or SSRF during login/pagination | Strict same-origin check on form `action` and pagination links; `validate_public_url` on every hop; never cache authenticated fetches; redact secrets/CSRF/session cookies in logs. |
| Slice ID churn breaking `/inspect` → `/open` consistency | Keep slice IDs deterministic from section/table/content identity; atomic cache write in `InspectService` from the single `extract_all()` pass. |
| Exceeding 64 KiB / 256 KiB / 200-slice caps | Retain strict cap trimming loops in `FindService`, `InspectService`, and `OpenService`, and add oversized-payload tests. |
| Non-contract `SliceKind` values | Keep wire `kind` strictly `"section" | "table" | "chart"`. |
