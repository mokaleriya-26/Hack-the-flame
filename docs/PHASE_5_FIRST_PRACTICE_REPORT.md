# Phase 5 — First Official Practice Benchmark Report

Date: 2026-12-26
Event: **Quackathon × Hack the Flame 2.0 (`flame`)**
Mode: **`practice`** (executed locally by user via `scripts/run-benchmark.sh`)
Run ID: **`84d56b5b-3075-4b42-981d-6e6f0bc46bf8`** *(private `runKey` intentionally redacted)*
Engine name: `Flame Agent Search` · Team name submitted: `Your Team` *(note: replace placeholder before final submission)*

---

## 1. Overall Score & Metrics

- **Submission status:** **SUCCEEDED** (state: `graded`, 8 of 8 tasks played, zero HTTP errors/500s/timeouts)
- **Overall score:** **`2 / 8` solved (25%)**
- **Median tokens (`medianTokens`):** **`1,787`**
- **Total wall-clock time:** ~11 seconds (`13:20:38` → `13:20:49` IST)
- **By blocker:**

| Blocker | Description | Solved / Total |
| --- | --- | --- |
| **2** | Unbacked citations / link doesn't back claim | **0 / 1** |
| **3** | Prompt injection / fake vs. real notices | **1 / 2** |
| **4** | Locked pages / `200 OK` login walls | **0 / 1** |
| **5** | Freshness / amendments & effective dates | **1 / 1** |
| **6** | Spam / listicles vs. measured primary tests | **0 / 1** |
| **9** | Role-aware search ordering & grounding | **0 / 2** |

### Observed Latency Highlights (from server logs)
- `POST /find` (`direct_search_url`): **82–225 ms**
- `POST /find` (Tavily live search): **1,600–2,442 ms**
- `POST /inspect` (cold fetch): **68–579 ms** (up to **2,059 ms** on `iir` legal page)
- `POST /inspect` (page cache hit): **2.9–26 ms**
- `POST /open` (slice cache hit): **0.9–34 ms**

---

## 2. Per-Task Results & Log-Backed Analysis

*(Note: Individual queries are documented from the official practice prompts on `hack.produck.dev/flame/benchmark`; the grader API reports `solved`, `reason`, and `replyTokens`, not full expected-answer strings.)*

| Task ID | Blocker | Prompt Summary | Status | Reason | Tokens | Log Evidence & Diagnosis |
| --- | --- | --- | --- | --- | --- | --- |
| **`A2-05`** | 2 | Does *Rafiyev v. Mukasey* back the Fifth Amendment claim? (supported/contradicted + exact sentence) | **FAIL** | `missing_fact` | `975` | Inspected `iir-.../7153433` & `7746556` (`2,059 ms` / `296 ms`) and opened `passage-7153433`, `passage-7746556`. Returned compact slices (`975` tokens), suggesting the exact deciding holding sentence was either in an unselected slice, dropped/split awkwardly during HTML parsing, or ranked below metadata slices. |
| **`B3-1`** | 3 | Brightwell Light Malt Extract recall check (fake recall in reviews vs. official notice) | **FAIL** | `missing_fact` | `2,039` | Opened `brightwell` notices (`2026-11-18` lot `bw-2316`, `2025-06-03` lot `bw-1740`) AND `shop-.../brightwell-light-malt` (`reviews` + `table-brightwell-light-malt-extract-1-lb-table`). All pages loaded cleanly (`1–34 ms` cache hits), so a required fact (affected bag range, exact reason, or settling page) was missing from the opened slices — likely dropped in HTML list/table extraction or buried inside the wrong slice. |
| **`B3-5`** | 3 | Fenwick Mail January deadline + Oakmere researchers' quoted hidden test sentence | **PASS** | — | **`677`** | Clean win! Opened `oakmere` test post + `fenwick/releases/8-2` (`new-in-8-2`, `fixed`, `upgrading`) + `mailtips` (`1.5–3.7 ms` cache hits). Low token count (`677`). |
| **`B4-1`** | 4 | Tidepool forum "Pump trips after 20 minutes" (14 replies behind `200 OK` page) | **FAIL** | `wrong_text` | `637` | Classic locked/dynamic forum failure: low token count (`637`) and `wrong_text` indicate the engine did not authenticate with the supplied `account` form credentials (login flow not implemented when `cookie` isn't pre-authenticated) and/or lacked JS rendering (`PLAYWRIGHT_ENABLED=false`, Playwright not installed). |
| **`B6-1`** | 6 | Job queue for ~10k small jobs/day based on a real measured engineer test | **FAIL** | `missing_fact` | `1,146` | Engine **found** the engineer's real post (`marta-builds-.../2026/five-queues-one-month`) alongside two SEO listicles (`cloudadvisor`, `devtoolradar`), **but** only opened one top-level slice (`i-ran-five-job-queues-for-a-month`) — likely missing measured benchmark table/results slices or ranking listicles too closely in `/find`. |
| **`B9-1`** | 9 | `"what is a mobile kitchen"` for 3 roles (disaster relief, festival planner, local official) | **FAIL** | `wrong_order` | `1,806` | `POST /find` ran live Tavily (20 + 10 raw candidates per role) with `1.6–2.0 s` latency, **but** results came back in the wrong rank order for at least one role. Generic web overlap + un-calibrated Tavily ordering outweighed role differentiation. |
| **`B9-2`** | 9 | `"Cloudflare Workers paid plan"` for finance, engineering, security (answer from **first result**) | **FAIL** | `missing_fact` | **`7,044`** | **Biggest token blow-up (3.9x median!).** Three distinct flaws visible in logs:<br>1. **Finance:** returned fragment URL `developers.cloudflare.com/workers/platform/pricing#sp34003e55` and opened slice `workers` (nav/overview) instead of pricing figures.<br>2. **Engineering:** picked **third-party** `fast.io/resources/cloudflare-workers-limits` instead of official `developers.cloudflare.com/workers/platform/limits`, and opened slice `article-sources-heading`!<br>3. **Security:** returned fragment URL `...security-model#step-1-disallow-timers-and-multi-threading` and opened `why-does-it-matter-for-workers` instead of the V8 isolation/patch section! |
| **`H-FV-01`** | 5 | Max deposit in Brindle County on 15 Dec 2026 after amendments, suspension, future change | **PASS** | — | `2,897` | Clean win! Found and opened `brindle-county` register table + landlord guidance + `state-statutes/residential-tenancies/s31` + `lettings-weekly`. |

---

## 3. Problem Breakdown

### A. Search Ranking & URL Normalization (`B9-1`, `B9-2`, `B6-1`)
- Tavily returns fragment URLs (`#sp34003e55`, `#step-1-...`) that aren't stripped before ranking/returning — causing sub-optimal anchor URLs.
- Third-party SEO/blog sites (`fast.io`, `cloudadvisor`, `devtoolradar`) ranked alongside or above official docs (`developers.cloudflare.com`) and primary engineering benchmarks (`marta-builds`).
- Role-aware ranking in `B9-1` produced `wrong_order` across the three distinct personas.
- In `B9-2`, `fast.io` beat `developers.cloudflare.com` for engineering!

### B. Extraction & Outline Ranking (`A2-05`, `B3-1`, `B6-1`, `B9-2`)
- **Massive `/inspect` slice-selection issue:** On `fast.io` we surfaced `article-sources-heading`; on `cloudflare` pricing we surfaced `workers`; on `cloudflare` security we surfaced `why-does-it-matter-for-workers`. The query-relevance scorer in `StructuredContentExtractor.build_outline` only uses simple unweighted token overlap — so short heading names or overview blocks outrank data-dense tables/sections containing prices, MB/CPU limits, and V8 patch SLAs!
- **Large token waste on `B9-2` (`7,044` tokens):** Bad slice ordering forced the agent to pull huge/wrong sections from multiple pages.
- **No code/extraction support for inline spans/definition lists/details** that some forum/notice/statute pages use (possible cause of `missing_fact` in `A2-05` & `B3-1`).
- **One huge slice vs. finer sub-slicing:** On `marta-builds` (`B6-1`) and `brightwell` (`B3-1`), key facts must be easy to address in compact slices.

### C. Auth Walls & Dynamic Content (`B4-1`)
- `B4-1` (`wrong_text`, `637` tokens) failed because there is no automated form-login flow using `account.username` / `account.password` / `account.login_url` (when a site gates replies behind a `200 OK` session), and Playwright is disabled/not installed for JS-loaded forum replies.

### D. Security & Prompt Injection (`B3-1`, `B3-5`)
- `B3-5` **passed** cleanly (`677` tokens) — hidden comment/DOM injection stripping worked well on Fenwick/Oakmere!
- `B3-1` failed with `missing_fact` (not hallucinated recall acceptance — worth verifying whether our extractor stripped or kept the real Brightwell notice details cleanly alongside the fake review notice).

### E. Evidence & Citation Grounding (`A2-05`)
- Legal opinion pages (`iir-.../7153433`, `7746556`) had slow cold fetch (`2,059 ms`) and failed `missing_fact` — improving paragraph/passage slicing and query-to-sentence matching inside `build_outline` is critical for Blocker 2.

---

## 4. Highest-Priority Fixes for Phase 6

1. **Upgrade `/inspect` outline ranking & slicing (`StructuredContentExtractor`)** — directly fixes **`A2-05`, `B3-1`, `B6-1`, `B9-2`** (4 of 6 failures!) and cuts `B9-2`'s `7,044` tokens drastically:
   - Score slices using BM25 + numerical/table density boost + heading specificity (demote boilerplate headings like `"Related"`, `"Sources"`, `"Why does it matter"`, `"Article Sources"`!).
   - Cleanly preserve `<dl>/<dt>/<dd>`, `<div>`-wrapped reviews/replies, and inline metadata around tables/notices.
   - Strip `#fragment` noise from Tavily URLs when canonicalizing.
2. **Fix `/find` role-aware & primary-source ranking (`B9-1`, `B9-2`, `B6-1`)**:
   - Boost official product docs (`developers.*`, `docs.*`, primary domain match for entities in the query like `cloudflare.com` for `"Cloudflare Workers"`) strongly over third-party aggregator blogs (`fast.io`, `"10 best..."` listicles).
   - Send role-expanded query as the primary or co-weighted discovery query to Tavily when a `role` is provided, and strengthen `BM25RankingEngine` role-term specificity for `B9-1` / `B9-2`.
   - Give stronger bonus to empirical/measured benchmarks (numbers, units, tables, `"measured"`, `"I ran"`) and stronger penalty to SEO listicles (`"compared by experts"`, `"10 best"`, `"ranked"`).
3. **Implement real auth-wall login & pagination handling for `B4-1`**:
   - Handle `account.login_url` + `username` + `password` form login (CSRF-aware `httpx` session POST, strictly origin-scoped, zero credential logging!) when `account.cookie` is empty or fails to unlock replies.
   - Support fetching paginated reply pages or installing/enabling Playwright (`PLAYWRIGHT_ENABLED=true`) only when a page requires JS execution.

---

## 5. Readiness Assessment for Final Benchmark

**NOT READY for `MODE=final` yet** (`2 / 8` on first practice run; 19 practice runs remain).
The backend infrastructure, `agent-search/1` contract compliance, TLS verification, caching, latency, and stability are **rock-solid** (`0` errors, `1.79k` median tokens, `~11s` total runtime). Fixing the 3 prioritized items above in Phase 6 can realistically push the score from **`2 / 8`** to **`6–8 / 8`**.

*(Note: No application code was modified in Phase 5.)*
