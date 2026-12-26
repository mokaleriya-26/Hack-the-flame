# Phase 3 — Benchmark Compatibility & Results

Date: 2026-12-26
Benchmark runner: `benchmarks/run-benchmark.sh` (`agent-search/1`, event `flame`)

## 1. Compatibility Status

| Check | Status | Notes |
| --- | --- | --- |
| `POST /find` request schema (`contract`, `query`, `role`, `freshness`, `source`, `account`) | **Compatible** | Matches `https://hack.produck.dev/flame/benchmark` |
| `POST /find` response schema (`results[]`: `url`, `title`, `date`, `trust`, `why`) | **Compatible** | Max 10 items, `why <= 300 chars`, `date` `YYYY-MM-DD | null`, `trust` `0..1`, strict `64 KiB` cap |
| Error envelope (`{ "error": { "code", "message" } }`) | **Compatible** | Uses official codes (`unsupported`, `internal`, `not_found`, `blocked`) |
| No 3xx redirects | **Compatible** | `redirect_slashes=False` |
| `account` credential handling | **Compatible** | Never logged, never cached, cookie origin-scoped |
| `benchmarks/run-benchmark.sh` `MODE=check` | **Pending Phase 4** | Requires `/inspect` and `/open` to return HTTP `200` (currently Phase 2 `501` placeholders) |
| Live `MODE=practice` run | **Not executed** | Requires organizer Flame team `PASS` + Phase 4 `/inspect` and `/open` |

## 2. Offline Practice-Scenario Simulation Results

No live benchmark score is claimed. The following offline unit tests exercise `/find` capabilities corresponding to public practice blockers using mocked fixtures (`pytest`):

- **Role-aware ranking (`B9-1`, `B9-2`):** `SmartQueryProcessor` + `BM25RankingEngine` ranked distinct role-matched documents `#1` for `finance`, `engineering`, and `security` on `"Cloudflare Workers paid plan"`, and expanded `"what is a mobile kitchen"` distinctly for disaster relief, festival planner, and local official roles.
- **Spam & authority (`B6-1`):** `TrustScorer` + `SpamDetector` ranked primary technical docs above affiliate/keyword-stuffed clickbait pages.
- **Freshness (`H-FV-01`):** `DefaultFreshnessChecker` distinguished current vs. stale dates within `max_age_days`, flagged contradictory dates, did not fabricate missing dates, and capped crawl-date freshness when amendment/suspension cues appeared.
- **Direct `source.search_url` parsing:** Tested with mocked JSON, Brave nested JSON, and HTML result pages (including relative link resolution and `<time datetime>` extraction).

## 3. Live External Search Status

- **Real external search results retrieved?** **No** — no `SEARCH_PROVIDER_URL`, `BRAVE_SEARCH_API_KEY`, or `TAVILY_API_KEY` is configured in `.env`, and no benchmark `source.search_url` was provided.
- Calling `POST /find` without a source or configured provider honestly returns `HTTP 501` with `error.code="unsupported"` (never manufactures fake results).

## 4. Next Step for Real Benchmark Run

Once **Phase 4** implements `POST /inspect` and `POST /open`, run:
```bash
export ENGINE_CMD=".venv/bin/python server.py --port 8787"
export PORT=8787
bash benchmarks/run-benchmark.sh
```
and then proceed to `MODE=practice` with your Flame team `PASS`.
