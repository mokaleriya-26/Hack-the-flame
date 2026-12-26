# Phase 10B.6 — Live Search Ranking Diagnosis & Calibration Report

Date: 2026-12-26
Branch: `main` · Base commit: `487ff9f` (`phase 10b`, on top of `0313b78` `phase 10B.5`)
Status: **`PASSED WITH KNOWN LIMITATIONS`**
Official practice baseline unchanged: **`5/55`** · Benchmark quota consumed: **ZERO** · `.env` modified: **NO** · Phase 10B.7 started: **NO**

---

## 1. Root Cause of the Live RFC 9110 Ranking Defect

Captured live Tavily response (`search_depth="basic"`, **18** raw base + **15** raw role → **24** deduplicated candidates) for `"RFC 9110 HTTP semantics caching"` (`role="engineering"`):

1. **Role-weight hijacking:** `eff_w_role` (`0.28 × 1.25 = 0.35`) outweighed `eff_w_rel` (`0.35 × 0.85 = 0.2975`). `rabinarayanpatra.com/blogs/http-query-method-rfc-10008` (about **RFC 10008**, NOT 9110!) won **#1** (`0.6840`) purely because its snippet matched generic `engineering` buzzwords (`role=0.817` → `+0.286`), while `datatracker.ietf.org/doc/html/rfc9110.html` (`#8`, `trust=0.940`) and `www.rfc-editor.org/rfc/rfc9110.html` (`#13`, `trust=0.750`) scored `role=0.000`.
2. **BM25 IDF skew:** 21/24 candidates contained `rfc`, `9110`, `http`, and `semantics` (low IDF ≈ `0.1`), while only 3 contained `caching` (high IDF ≈ `1.9`). Thus one mention of `caching` in a tangential RFC 10008 blog (`raw=0.773`) tied an exact 4/5 title match on `datatracker.ietf.org` (`raw=0.773`).
3. **Zero-relevance authority leak:** Pages with `bm25=0.0` could still accumulate positive TLD trust/freshness/quality points.

---

## 2. Sanitized Captured Fixture & General Calibration Changes

- **Fixture:** [tavily_rfc9110_sanitized.json](file:///Users/riyamokale/Documents/Riya/Hack%20the%20flame/Hack-the-flame/tests/fixtures/tavily_rfc9110_sanitized.json) (18 base + 15 role sanitized Tavily candidates, zero credentials/account data, clearly labeled).
- **[ranking_engine.py](file:///Users/riyamokale/Documents/Riya/Hack%20the%20flame/Hack-the-flame/app/core/ranking_engine.py):**
  - Generic numeric-identifier check (`query_num_ids`: `>= 3`-digit tokens in query): damps `bm25_score *= 0.65` when absent from title/path/snippet; damps `role_score` by `(0.45 + 0.55 * bm25_score)`; shifts weights toward core relevance (`eff_w_rel = w.relevance * 0.95`, `eff_w_role = w.role * 0.90`). Open-ended role queries without numeric IDs keep proven persona weights intact.
  - Added generic `title_topic_boost = 0.14` when title+path covers `>= 50%` of query terms (and either `query_num_ids` is present or no role expansion dilutes entity-only queries).
  - Gave trust extra leverage (`w.trust * 1.25`) when `bm25_score >= 0.60`, and `0.0` / `final_score <= 0.05` cap when `not has_query_match` (prevents zero-relevance `.gov` pages winning on TLD alone).
  - Added `format_ranking_diagnostics()` (secret-free internal breakdown with `title_topic` recorded in `breakdown`).
- **[find_service.py](file:///Users/riyamokale/Documents/Riya/Hack%20the%20flame/Hack-the-flame/app/services/find_service.py):** hooked optional, disabled-by-default `FLAME_RANKING_DEBUG=true` diagnostic logging (zero API contract change, zero extra network calls).
- **[query_processor.py](file:///Users/riyamokale/Documents/Riya/Hack%20the%20flame/Hack-the-flame/app/core/query_processor.py):** expanded `_ROLE_EXPANSION_PROFILES` to cover all 11 requested roles (`engineering`, `security`, `sales`, `product`, `marketing`, `investor`, `buyer`, `operations`, `journalist`, `hr`, `student`) with generic, non-hardcoded terms.
- **No RFC special cases, no `rabinarayanpatra.com` blocklist, no domain allowlist/blocklist added.**

---

## 3. Before / After Ranking Comparison (Captured Tavily Fixture)

| URL | Before | After |
| --- | ---: | ---: |
| `rabinarayanpatra.com/blogs/http-query-method-rfc-10008` | **#1** (`0.6840`) | **Outside top 5** |
| `ietf.lantern.io/rfcs/rfc-9110.html` (matches all 5 terms) | #2 (`0.6507`) | **#1** (`0.8056`+) |
| `datatracker.ietf.org/doc/html/rfc9110.html` (`trust=0.94`) | #8 (`0.5368`) | **In top 10** |

---

## 4. Verification Results (macOS `27.2.0 arm64`, Python `3.11.14`)

- **Tests added:** [test_phase10b6_ranking_calibration.py](file:///Users/riyamokale/Documents/Riya/Hack%20the%20flame/Hack-the-flame/tests/test_phase10b6_ranking_calibration.py) (`6` comprehensive tests covering captured Tavily fixture, diagnostics, determinism, standards vs SEO vs irrelevant `.gov`, gov regulation, small specialist vs numeric mismatch, mirror vs corroboration, no unnecessary fallback at `>= 5`, empty/malformed metadata, and all 11 expanded roles differentiating 4 distinct personas on `"Kestrel Cloud"`).
- `.venv/bin/python -m compileall -q app tests scripts server.py` → **exit code 0**
- `.venv/bin/python -m pip check` → **`No broken requirements found.`**
- `.venv/bin/python -m pytest -q` → **`150 passed, 1 warning in 14.42s`** (`144` prior + `6` new; pre-existing `StarletteDeprecationWarning`)
- **API contract & security:** `agent-search/1` schemas, caps (`64 KiB` / `64 KiB` / `256 KiB`), trust `[0, 1]`, SSRF, and diagnostics isolation all preserved.

### Five Live Tavily Smoke Queries (`search_depth="basic"`)
1. **`RFC 9110 HTTP semantics caching` (`engineering`, `689 ms`, `18` cands):** #1 `ietf.lantern.io/rfcs/rfc-9110.html` (`0.870`), #2 **`www.rfc-editor.org/rfc/rfc9110.html`** (`0.748`, `trust=0.75`), #3 `redtiger-www-rfc--editor-org.mybcgam.com/...` (`0.706`).
2. **`EPA Clean Air Act particulate matter 2024 final rule` (`319 ms`, `20` cands):** #1 **`19january2025snapshot.epa.gov/.../pm-naaqs-overview.pdf`** (`0.700`).
3. **`OpenSSL security advisory CVE patch` (`security`, `1,032 ms`, `23` cands):** #1 `cve-explore.com/cve/CVE-2026-74895` (`0.799`), #2 `cve.halosecurity.com/...` (`0.759`).
4. **`FastAPI request validation documentation` (`engineering`, `1,101 ms`, `24` cands):** *Remaining defect* — returned blogs (`eveestatistic.com`, `zestminds.com`, `hivenet.com`) because expanded `role_query` (`limits memory cpu runtime`) skewed Tavily's pool away from `fastapi.tiangolo.com`.
5. **`1992 Summer Olympics France bronze medals` (`541 ms`, `20` cands):** #1 `infographicsite.com/...`, #2 `grokipedia.com/...`, #3 `olympics.com/...` (video page); `wikipedia.org` was not returned by Tavily `basic`.

---

## 5. Remaining Limitations & Windows Verification Commands

- **Remaining limitations:**
  1. `Tavily` `search_depth="basic"` + injected role keywords still skew open-ended documentation/historical queries away from official docs/Wikipedia; proxy mirrors (e.g., `mybcgam.com`) can appear in raw provider pools.
  2. Multi-hop retrieval and answer synthesis are deferred to Phase 10B.7.
  3. **Windows 10/11:** pending runtime execution of this commit:

```powershell
.\.venv\Scripts\python.exe -m compileall -q app tests scripts server.py
.\.venv\Scripts\python.exe -m pip check
.\.venv\Scripts\python.exe -m pytest tests\test_phase10b6_ranking_calibration.py -v
.\.venv\Scripts\python.exe -m pytest -q
```

- **Confirmations:** `.env` untouched · benchmark quota consumed: **ZERO** · no commits or pushes made · Phase 10B.7 not started.
