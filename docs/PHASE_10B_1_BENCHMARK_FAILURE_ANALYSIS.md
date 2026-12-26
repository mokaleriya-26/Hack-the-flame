# Phase 10B.1 — Official Benchmark Failure Analysis & Remediation Plan

Date: 2026-12-26
Engine: `Flame Agent Search` · Team: `Phoenixby Riya` · Commit: `3999584` (`main`)
Latest Official Result: **`5 / 55`** solved · Rank **`53`** · Median tokens: **`3,374`** (`graded`)
Scope: **Read-only audit** (zero application code modified, zero `.env` changes, zero benchmark quota consumed).

> **Honesty notice:** The detailed private per-task result page is unavailable. **No individual task-level failure reasons are invented here.** All evidence below comes directly from (a) current source code, (b) official blocker totals, and (c) aggregate statistics from our own local public-page `data/cache.db`.

| Blocker | Description | Solved | Rate |
| --- | --- | ---: | ---: |
| 1 | The whole page comes back | 1/15 | 6.7% |
| 2 | The link doesn't back the claim | 0/9 | 0.0% |
| 3 | Pages can give orders | 1/2 | 50.0% |
| 4 | Locked pages look empty | 0/1 | 0.0% |
| 5 | Old pages win | 1/6 | 16.7% |
| 6 | Spam looks like an answer | 0/1 | 0.0% |
| 7 | Charts and tables get lost | 2/8 | 25.0% |
| 9 | Everyone gets the same results | 0/4 | 0.0% |
| 10 | One answer needs many pages | 0/9 | 0.0% |

---

## 1. Current Architecture & Verified Forensic Telemetry

### Pipeline Overview
- **`POST /find`** → `FindService` → `SmartQueryProcessor` → `SQLiteSearchCache` → `CompositeSearchEngine` (`DirectSearchUrlProvider` / `TavilySearchProvider`) → `PromptInjectionFilter` + `inspect_suspicious_url` → `BM25RankingEngine` → `SourceComparator` (snippets only) → `FindResponse` (≤10 results, ≤64 KiB).
- **`POST /inspect`** → `InspectService` → `SafeWebpageFetcher` (HTTP-first + optional `PlaywrightBrowserManager` + same-origin login/pagination) → `StructuredContentExtractor` (HTML/PDF/text) → `SQLitePageCache` (stores ALL slices + duplicates `page_warnings` onto every slice) → `PageVersionTracker` → `rank_slices()` → `InspectResponse` (≤200 slices, ≤64 KiB).
- **`POST /open`** → `OpenService` (cache-first) → `PromptInjectionFilter` → `DefaultFreshnessChecker` → `DefaultEvidenceVerifier` (**called with `query=None` on wire!**) → `OpenResponse` (≤256 KiB).

### Aggregate Local `data/cache.db` Evidence (Public Pages Only)
- `search_cache`: `99` rows · `page_cache`: `191` rows (`13` PDFs) · `slice_cache`: `4,429` rows (`209` URLs, avg **`21.2`** slices/URL, `20` URLs >50 slices) · `page_versions`: `194` rows.
- **Slice sizes by kind:**
  - `section`: `3,443` rows · avg `282.5` tok · **max `51,783` tok** (`207,129` chars in single `financial-review` slice on `microsoft.com/investor/reports/ar23`; `44,725 B` `overview-part-2` on `aws.amazon.com/lambda/pricing`!)
  - `table`: `921` rows · avg `278.6` tok · max `1,636` tok
  - `chart`: `65` rows · avg `40.6` tok · max `375` tok
- **Warning codes (1 per cached URL):** **`injection`: `82 / 191` (`42.9%`!)** (`44×` `hidden_html_tag`, `19×` `unsafe_scheme`, `12×` `hidden_anchor`, `4×` `hidden_anchor+unsupported_scheme`, `2×` `unsupported_scheme`, `1×` real visible directive), `other`: `26`, `partial`: `21`.
- **Page flags (unauthenticated cached pages only):** `req_br: 0`, `used_br: 0`, `login: 0`, `pdf: 13`. *(Note: login-gated pages are never cached, so this does not prove what happened on Blocker 4.)*
- **Low-trust domains seen in cached `/find` outputs:** `chegg.com`, `grokipedia.com` (AI-wiki mirror), generic news/aggregator pages.

---

## 2. Proven Implementation Defects vs. Root-Cause Hypotheses

### Proven Defects (Verified Directly in Source Code & `cache.db`)
1. **Unbounded single slices & bloated outlines (`content_extractor.py`, `inspect_service.py`):**
   - `review`/`reply` cards and `_split_lines_preserving_paragraphs()` do not split inside huge single lines/blocks, producing up to **`51,783` tokens (`207 KB`)** in one slice.
   - `InspectService` returns up to `200` slices (until `64 KiB` is full) and copies all `page_warnings` into every cached slice, inflating response noise and driving **`3,374` median tokens** (vs. top leaderboard engines at `460`).
2. **`DefaultEvidenceVerifier` is dead code on live `POST /open` (`app/api/routes/open.py:34`):**
   - Official `agent-search/1` `POST /open` has no `query` field, so `open_slice()` runs with `query=None`. Every Phase 6/8 judicial holding boost, negative-holding qualifier, quote selector, and polarity check in `evidence_verifier.py` is **never executed** during official benchmark `/open` calls.
3. **42.9% false-positive `injection` warnings & over-eager CSS stripping (`security_filter.py`, `content_extractor.py`):**
   - `_strip_hidden_and_boilerplate()` flags `hidden_html_tag` as `injection` whenever *any* element is hidden, even without injection text.
   - `inspect_suspicious_links_in_html()` flags harmless `javascript:void(0)` buttons, `aria-hidden="true"` icon anchors, and `mailto:`/`tel:` links as `injection`.
   - Unconditionally decomposing `display:none` containers risks removing legitimate collapsed tabs, pricing toggles, footnotes, or accordions.
4. **PDF extraction drops pages >100 and misses borderless financial tables (`content_extractor.py:_extract_pdf`):**
   - Hard cap at `100` pages silently omits the back half of long SEC 10-K filings.
   - `find_tables()` misses borderless/whitespace-aligned tables (common in 10-K statements & statistical reports).
   - Whole PDF pages (`~6.7 KB`/page) are emitted as single coarse slices.
5. **Missing role profiles & basic single-shot search (`query_processor.py`, `search_engine.py`):**
   - `_ROLE_EXPANSION_PROFILES` omits common roles (`sales`, `product`, `marketing`, `investor`, `buyer`, `operations`, `journalist`, `hr`, `student`).
   - `TavilySearchProvider` uses `search_depth="basic"` with no low-quality aggregator down-ranking (`chegg.com`, homework/mirror sites) and stops fallback on the first non-empty result list.
   - `CompositeSearchEngine` performs no multi-hop sub-query decomposition (`H-MH-*` multi-hop queries).

### Root-Cause Hypotheses (Plausible — Cannot Confirm Without Private Task Logs)
- **Blocker 1 (`1/15`):** Oversized slices + noisy outlines + top-200 dumping likely force the grading agent to exceed token budgets or miss compact target facts.
- **Blocker 2 (`0/9`):** Without `query` on `/open`, legal-opinion slices must surface the deciding holding *and* preserve case citations right inside `/inspect` titles/chunks; current paragraph splitting may separate citations from holdings or rank syllabus/headnotes poorly.
- **Blocker 4 (`0/1`):** Either `PLAYWRIGHT_ENABLED=true` was not passed during the run, or the target login form/CSRF/session flow did not unlock JS-rendered replies within HTTP + single-render bounds.
- **Blocker 5 (`1/6`):** Live Tavily results may return undated pages or older cached versions where `Last-Modified` / publication dates compete with amendment/effective dates; `FreshnessChecker` also doesn't strongly penalize undated/stale secondary pages against official dated specs/releases.
- **Blocker 6 (`0/1`):** Spam/listicle penalties may still be too weak relative to Tavily's default ranking when comparing primary measured engineering writeups against SEO roundups.
- **Blocker 7 (`2/8`):** Borderless PDF tables, >100-page 10-K filings, and wide HTML tables (>1,000 tokens) likely caused missed or truncated values.
- **Blocker 9 (`0/4`):** Role profiles + snippet-only `role_score` damping + Tavily returning similar base candidates for different roles likely prevented distinct top-1 persona answers.
- **Blocker 10 (`0/9`):** Multi-hop questions require surfacing bridge entities in `/find` and compact cross-linked sections in `/inspect`/`/open`; single-shot `search_depth="basic"` + bloated slices exhaust the agent's budget before completing hop 2/3.

---

## 3. Blocker-by-Blocker Implementation & Gap Audit

| Blocker | Current Status | Key Existing Tests | Missing Tests | Key Files to Change |
| --- | --- | --- | --- | --- |
| **1 — Whole page returned (`1/15`)** | Coarse section cap bypassed; 200-slice outline bloat; duplicate warnings. | `test_phase9_generalization::test_blocker1` (clean synthetic HTML). | Single-line 100 KB block splitting; compact top-K outline; token budget test matching real 10-K/pricing DOM. | `content_extractor.py`, `inspect_service.py` |
| **2 — Link doesn't back claim (`0/9`)** | `EvidenceVerifier` dead on wire `/open`; legal holding boost only in `rank_slices` title check. | `test_phase8_remediation`, `test_phase6_completion`. | `/inspect` ranking of judicial majority holding vs. dissent/background/headnote when `/open` has no `query`. | `content_extractor.py`, `ranking_engine.py`, `trust_scorer.py` |
| **3 — Pages give orders (`1/2`)** | Strong detection, but **42.9% false positives** and possible content loss in hidden tabs. | `test_phase9_generalization::test_blocker3`, `test_phase9_real_browser`. | False-positive suite (`javascript:void(0)`, `aria-hidden` icons, `mailto:`, collapsed benign accordions with no injection directives). | `security_filter.py`, `content_extractor.py` |
| **4 — Locked pages empty (`0/1`)** | CSRF form login + pagination + optional Playwright built & unit-tested; runtime flag defaults `False`. | `test_phase6_regressions`, `test_phase9_real_browser`. | Authenticated multi-step login + JS-hydrated reply rendering end-to-end; safe wait after `networkidle` for delayed fetches. | `webpage_fetcher.py`, `browser_manager.py`, `config.py` (docs only) |
| **5 — Old pages win (`1/6`)** | `detect_date_labels()` + `D:` PDF date integrated. | `test_phase6_completion`, `test_phase9_generalization::test_blocker5`. | Relative dates, versioned spec pages (v1 vs v2/patch), undated mirror vs. dated official changelog. | `freshness_checker.py`, `ranking_engine.py`, `trust_scorer.py` |
| **6 — Spam looks like answer (`0/1`)** | Measured-data boost & hype penalty added. | `test_phase8_remediation`, `test_phase9_generalization::test_blocker6`. | Real-world homework/AI-wiki spam domains (`chegg`, thin mirror wikis, Q&A clones) vs. primary benchmarks. | `spam_detector.py`, `trust_scorer.py`, `ranking_engine.py` |
| **7 — Charts/tables lost (`2/8`)** | HTML table + SVG + bordered PDF `find_tables()`. | `test_phase9_real_pdf`, `test_phase9_generalization::test_blocker7`. | Borderless/column-aligned PDF tables, PDF >100 pages with TOC/query targeting, row-chunked large HTML tables preserving `<thead>`! | `content_extractor.py` |
| **9 — Same results (`0/4`)** | Role interleaving works, but `_ROLE_EXPANSION_PROFILES` incomplete. | `test_phase8_remediation`, `test_phase9_generalization::test_blocker9`. | Unseen roles, role-specific query wording, first-result authority + role separation. | `query_processor.py`, `ranking_engine.py`, `search_engine.py` |
| **10 — Multi-hop (`0/9`)** | **Not implemented** (single-shot `/find`, snippet-only `SourceComparator`). | None dedicated. | Entity/relation preservation across compact outlines, sub-query extraction heuristics, multi-hop synthetic fixtures. | `query_processor.py`, `search_engine.py`, `content_extractor.py` |

---

## 4. Prioritized Remediation Roadmap & Exact Implementation Order

### Priority 1 — Strict Slice Chunking, Table Row-Chunking & Compact `/inspect` Outlines (Fixes Blockers 1, 7, 10 & cuts `3,374` → `<800` median tokens)
- **Files/functions:**
  - `app/core/content_extractor.py`: `_split_lines_preserving_paragraphs()` (enforce hard character split inside single huge lines at sentence/word boundaries), `reply`/`review` card emission (run through chunker!), `_extract_table_chunks()` (split large HTML tables >~30 rows into chunks repeating `<caption>`/`<thead>` header!), and `_MAX_SECTION_CHARS` target (~2,400–3,200 chars = ~600–800 tokens max per slice).
  - `app/services/inspect_service.py`: return compact, high-signal top-N outline slices (e.g., default capped cleanly inside `64 KiB` without dumping 150 noisy stub/footer slices), stop copying duplicate `page_warnings` into every slice in `slice_cache`.
- **Risk:** Low–Medium. Over-splitting a coherent paragraph can split a quote; mitigate with sentence-boundary splitting + small overlap (1 sentence) where needed, keeping deterministic `slice_id`s.

### Priority 2 — Fix `42.9%` False-Positive `injection` Warnings & Benign Collapsed UI Handling (Fixes Blocker 3 & reduces token noise/lost answers)
- **Files/functions:**
  - `app/core/security_filter.py`: `inspect_suspicious_url()` (ignore `javascript:void(0)`, `javascript:;`, `mailto:`, `tel:` as non-injection benign links), `inspect_suspicious_links_in_html()` (only flag `hidden_anchor` when target is external/suspicious or text contains injection cues, not `aria-hidden="true"` UI icons).
  - `app/core/content_extractor.py`: `_strip_hidden_and_boilerplate()` (only emit `code="injection"` when stripped hidden text actually matches `detect_injection_labels()` or suspicious directives — keep benign stripped menu/icon noise silent!). Keep stripping genuine hidden prompt injections strictly enforced.
- **Risk:** Low. Must include regression tests proving white-on-white, `display:none` override directives, HTML comment attacks, and malicious `javascript:alert(...)` links remain flagged and stripped.

### Priority 3 — Move Evidence & Legal-Holding Precision into `/inspect` + Borderless PDF & >100-Page Handling (Fixes Blockers 2, 7)
- **Files/functions:**
  - `app/core/content_extractor.py`:
    - Rank slices inside `rank_slices()` using holding/ruling/majority/negative-holding sentence signals **in slice content** (not just headings!) plus inline case citation attachment so `POST /inspect` surfaces the exact deciding passage even though `POST /open` has no `query`.
    - `_extract_pdf()`: increase safe page scanning cap (or two-pass TOC/keyword scan for PDFs >100 pages), add whitespace/column-aligned borderless table fallback for financial/statistical tables, and split large PDF pages into compact sub-page slices (~2,500 chars) instead of `6.7 KB` whole pages.
- **Risk:** Medium. Borderless PDF table heuristics can produce false table formatting on prose; gate on consistent numeric column alignment (`>= 3` aligned rows).

### Priority 4 — Search Authority, Spam/Mirror Filtering, Role Profiles & Multi-Hop Support (Fixes Blockers 5, 6, 9, 10)
- **Files/functions:**
  - `app/core/spam_detector.py` & `app/core/trust_scorer.py`: detect low-authority homework/scraper/AI-mirror patterns generically (thin Q&A wrappers, affiliate/homework paywall cues) and boost official primary domains (`.gov`, `.edu`, `sec.gov`, official docs/release notes/court reporters) when relevant to the query.
  - `app/core/query_processor.py`: expand `_ROLE_EXPANSION_PROFILES` cleanly (`sales`, `product`, `marketing`, `investor`, `buyer`, `operations`, `journalist`, `hr`, `student`) with disjoint, domain-agnostic terms.
  - `app/core/search_engine.py`: expose configurable `TAVILY_SEARCH_DEPTH` (default `"basic"`, optional `"advanced"` for richer snippets/precision), filter low-quality noise before returning, and allow fallback continuation when fewer than `min_candidates` (e.g., 3) survive deduplication.
  - `app/core/freshness_checker.py` & `app/core/ranking_engine.py`: strengthen version/patch/effective-date tie-breaking when queries request current rules or specific versions/dates.
- **Risk:** Medium. Raising `search_depth` increases Tavily latency/credits slightly — keep `"basic"` configurable as default and verify latency budget.

### Priority 5 — Auth/Dynamic Content Reliability (`Blocker 4: 0/1`)
- **Files/functions:**
  - `app/core/webpage_fetcher.py` & `app/core/browser_manager.py`: verify `PLAYWRIGHT_ENABLED=true` documentation for benchmark runs, ensure post-login redirect preserves cookies strictly within same origin, and handle delayed client-side hydration gracefully without infinite polling timeouts.
- **Risk:** Low. Strictly preserves HTTP-first and SSRF protections.

---

## 5. Verification Plan (macOS & Windows) & Acceptance Criteria

1. **Unit & regression tests (both OSes):**
   - `compileall` + `pip check` + full `pytest` (all `116` existing tests + new tests for: single-line 100 KB slice splitting, repeating `<thead>` table row-chunking, benign `javascript:void(0)` / `aria-hidden` zero false-positive `injection` warnings, true hidden injection still stripped, borderless PDF numeric table extraction, >100-page PDF indexing, `/inspect` legal-holding content scoring, expanded role profiles, and multi-hop bridge-term preservation).
2. **Offline replay on local cached public fixtures (`data/cache.db`):**
   - Confirm max slice token drops from **`51,783` → `<= 1,000`** tokens across cached pages.
   - Confirm false-positive `injection` warnings drop dramatically from **`42.9%`** while real injection tests remain **`100%` passing**.
   - Confirm `/find` → `/inspect` → `/open` median payload size drops by **`>= 60%`** on the large cached filings (`ar23`, `lambda/pricing`, `10-Q` PDFs).
3. **Cross-platform checks:** Run identical `compileall` + `pip check` + `pytest` on both macOS `arm64` and Windows 10/11 (confirming zero `WinError 32` and zero SQLite lock errors).
4. **Pre-benchmark gate (`MODE=check` only):** Pass local `MODE=check` with `PLAYWRIGHT_ENABLED=true` before approving the next single `MODE=practice` run.

**Exact Recommended Implementation Order:**
1. **Priority 1:** Slice hard-chunking, table row-chunking, compact `/inspect` outlines (`content_extractor.py`, `inspect_service.py`).
2. **Priority 2:** False-positive `injection` warning cleanup (`security_filter.py`, `content_extractor.py`).
3. **Priority 3:** `/inspect` legal-holding content ranking + borderless / >100-page PDF handling (`content_extractor.py`).
4. **Priority 4:** Authority/spam/role/freshness/search-depth hardening (`spam_detector.py`, `trust_scorer.py`, `query_processor.py`, `search_engine.py`, `ranking_engine.py`).
5. **Priority 5:** Dynamic/auth reliability check + `PLAYWRIGHT_ENABLED=true` practice-run config (`webpage_fetcher.py`, `browser_manager.py`).
