# Phase 10A.1 — Practice Benchmark Configuration Hardening Report

Date: 2026-12-26
Branch: `main` (`3999584`)
Code / `.env` modifications: **NONE** (`.env` intentionally untouched; `PLAYWRIGHT_ENABLED=true` verified via per-run shell override)
Benchmark quota consumed: **ZERO** (no `MODE=practice`, no `MODE=final`)

---

## 1. Playwright Activation Behavior

Inspected [config.py](file:///Users/riyamokale/Documents/Riya/Hack%20the%20flame/Hack-the-flame/app/config.py#L43), [dependencies.py](file:///Users/riyamokale/Documents/Riya/Hack%20the%20flame/Hack-the-flame/app/api/dependencies.py#L86-L94), [webpage_fetcher.py](file:///Users/riyamokale/Documents/Riya/Hack%20the%20flame/Hack-the-flame/app/core/webpage_fetcher.py#L592), and [browser_manager.py](file:///Users/riyamokale/Documents/Riya/Hack%20the%20flame/Hack-the-flame/app/core/browser_manager.py).

- **When `PLAYWRIGHT_ENABLED=false` (current default):** `_build_browser_manager()` returns `None`. Static HTTP, CSRF-aware form login, and same-origin pagination run normally; JS shells emit a `partial` warning suggesting `PLAYWRIGHT_ENABLED=true`.
- **When `PLAYWRIGHT_ENABLED=true`:** `_build_browser_manager()` instantiates `PlaywrightBrowserManager` (lazy-imported; Chromium `161.0.8219.4` already installed in `.venv`).
- **Static HTTP-first strictly preserved:** Browser rendering runs **only** when:
  `((requires_browser or (login_detected and session_cookie)) and self.browser_manager is not None)`.
  Ordinary static pages **never** launch Chromium.
- **Safety & lifecycle:** `timeout_seconds=15.0` (capped at `60.0`), `max_html_bytes=2 MiB`, `browser.close()` in `finally:`, SSRF checks on navigation + `page.route("**/*", _guard_route)` subresources + `final_url`, origin-scoped cookies, and full `StructuredContentExtractor` prompt-injection filtering on rendered HTML.
- **Pagination:** Same-origin pagination runs over HTTP after fetching/rendering (`max_pagination_pages=5`).
- **Latency trade-off:** On genuine JS shells (or a page that stays login-gated despite a session cookie), Chromium adds ~`0.8s–15s` (bounded by timeout). Static pages remain fast (no browser launch).

---

## 2. Recommended Browser Configuration

**Recommend `PLAYWRIGHT_ENABLED=true` inline for the practice run** (safe, strictly selective HTTP-first fallback; `.env` left untouched). Verified that `scripts/run-benchmark.sh` only unsets `EMAIL`, `RESUME`, and `PASS_PRIVATE_KEY` before spawning `ENGINE_CMD`, so `PLAYWRIGHT_ENABLED=true` propagates cleanly to `server.py`.

---

## 3. Official 55-Task Evaluation Behavior & Original 8 Coverage

Verified against live `https://hack.produck.dev/flame/benchmark` (read-only):

- **Current public practice task count:** **`55` tasks** (`Preview all 55 practice prompts. Values in braces are filled in during a run.`).
- **Evaluated scope:** A practice run evaluates the full **55-task** suite (previously 8 tasks when Phase 5 ran; leaderboard `total: 55` confirms 55-task runs are active).
- **Original 8 tasks present:** **YES — all 8/8 confirmed** (`A2-05`, `B3-1`, `B3-5`, `B4-1`, `B6-1`, `B9-1`, `B9-2`, `H-FV-01`).
- **Task-level reporting:** Runner prints `solved N of M` and a private result URL `https://bench.hack.produck.dev/run#<id>.<key>`, whose page/JSON exposes per-task `solved`, `reason`, and `replyTokens` (not hidden expected answers).
- **Quota accounting:** **1 non-void practice run = 1 quota unit** regardless of task count (`55` tasks = `1` unit).
- **Retries / resume:** Automatic `429 Retry-After` retries on `/steps` (up to `120s`) do **not** start a new run. Resuming an interrupted run with `MODE=practice RESUME="id.key" bash scripts/run-benchmark.sh` continues the **same** run ID and does **not** consume an extra quota unit.

---

## 4. Runner Safety Audit

- `MODE` defaults safely to `check` (quota-free).
- `practice` requires explicit `MODE=practice` plus `NAME`, `TEAM_NAME`, `EMAIL`.
- `final` cannot trigger accidentally (requires explicit `MODE=final`; finals window is open since Dec 26 `12:30 UTC / 18:00 IST`).
- Port `8787`: **FREE**.
- `ENGINE_CMD` for macOS: `.venv/bin/python server.py --port 8787` (Windows: `.venv\Scripts\python.exe server.py --port 8787`).
- Node.js: **`v26.3.0`** (`>= 22`, OK).
- Process cleanup: runner isolates `ENGINE_CMD` in its own process group and terminates it on `EXIT`/`INT`/`TERM`.
- Secret hygiene: `EMAIL`, `RESUME`, `PASS_PRIVATE_KEY` unset before engine spawn; no keys printed.

---

## 5. Team Identity & Quota Status

- **Team identity env vars in shell:** `NAME`, `TEAM_NAME`, `EMAIL`, `ENGINE_NAME` are **NOT SET** (must be supplied by the user — do not use placeholder `"Your Team"` or manipulate quota).
- **Quota (live-verified read-only):** Official rule is **50 non-void practice runs** (and 1 non-void final) shared by team name + IP address. Prior Phase 5 submission (`"Your Team"`, `practiceRuns=1`) leaves **49 / 50** remaining for that team/IP.

---

## 6. Local Quota-Free Validation Results

```bash
.venv/bin/python -m compileall -q app tests scripts server.py
PLAYWRIGHT_ENABLED=true .venv/bin/python -c "from app.config import get_settings; from app.api.dependencies import _build_browser_manager; s = get_settings(); print('playwright_enabled:', s.playwright_enabled, 'manager:', type(_build_browser_manager(s)).__name__)"
PLAYWRIGHT_ENABLED=true MODE=check ENGINE_CMD=".venv/bin/python server.py --port 8787" PORT=8787 QUERY="Pine Harbor ferry weekend schedule" bash scripts/run-benchmark.sh
```

- `compileall`: **exit code 0**
- Settings/wiring check: **`playwright_enabled: True manager: PlaywrightBrowserManager`**
- `MODE=check`: **`Engine smoke check passed.`** (`POST /find` 200 `972.62 ms`, `POST /inspect` 200 `3189.13 ms` static HTTP-first, `POST /open` 200 `2.67 ms`, clean shutdown)

---

## 7. Exact Command for the Eventual Practice Run (Do NOT Run Until Approved)

```bash
PLAYWRIGHT_ENABLED=true \
MODE=practice \
NAME="Your Real Name" \
TEAM_NAME="Your Registered Team Name" \
EMAIL="you@example.com" \
ENGINE_NAME="Flame Agent Search" \
ENGINE_CMD=".venv/bin/python server.py --port 8787" \
PORT=8787 \
bash scripts/run-benchmark.sh
```

*(Never pass `MODE=final` until you explicitly intend to use the single final submission.)*

---

## 8. Final GO / NO-GO Decision

**`NO-GO` pending user-supplied `NAME`, `TEAM_NAME`, `EMAIL` → `GO` for ONE `MODE=practice` run immediately after you provide them.**

Everything technical is verified and green (`PLAYWRIGHT_ENABLED=true` selective HTTP-first fallback works, `MODE=check` passes, `116/116` tests pass on both macOS and Windows, `TAVILY_API_KEY` configured, port `8787` free, `50`-run quota rule confirmed).

*Stopped after writing this report as instructed. Awaiting your approval before running `MODE=practice`.*
