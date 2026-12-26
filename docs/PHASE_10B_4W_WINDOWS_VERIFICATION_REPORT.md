# Phase 10B.4W — Windows 10/11 Combined Regression Verification Report

## 1. Summary & Final Status

**`PASSED WITH KNOWN LIMITATIONS`**

Combined Phase 10B.2 (slice optimization), Phase 10B.3 (security false-positive reduction), and Phase 10B.4 (legal evidence ranking & borderless/bounded PDF extraction) passed full verification on Windows 10/11 (`main` @ `d20bf95 phase 10B.4`):

- **`138 passed, 1 warning in 57.24s`** (exact parity with the macOS `138` baseline).
- Targeted suites: Phase 10B.2/3/4 (`22/22`), real PyMuPDF (`5/5`), real Playwright Chromium (`2/2`), SQLite lifecycle/concurrency (`8/8`).
- `compileall -q app tests scripts server.py`: **exit `0`**; `pip check`: **`No broken requirements found.`**
- All PDF limits (250-page, 400-slice/min-10, 600k-char/min-4000, time limit/min-0.5s) verified reaching `POST /inspect` as explicit `code="partial"` warnings.
- Live Windows API smoke test (`/`, `/health`, `/docs`, `/find` → `/inspect` → `/open`), SSRF blocking (`localhost`, `127.0.0.1`, `169.254.169.254`), `<= 4,000`-char slice cap, and response-size caps (`64 KiB` / `64 KiB` / `256 KiB`) all **passed**.
- **Only limitation:** The real Starbucks 10-Q PDF fixture is **not present locally** (`data/cache.db` is empty; no `.pdf` files in repository), so that replay could not be run offline without downloading external files (not performed).

---

## 2. Windows Environment & Starting Git State

| Item | Value |
| --- | --- |
| **Date** | `2026-12-26` |
| **OS / Architecture** | `Microsoft Windows NT 10.0.26300.0` (`AMD64`; `/health` reports `Windows 10 (AMD64)`) |
| **Python (`.venv`)** | `.\.venv\Scripts\python.exe` — `Python 3.11.9` |
| **Node.js** | `v22.17.1` |
| **PyMuPDF** | `1.28.2` |
| **Playwright** | `1.66.1` (Chromium `161.0.8219.4` + Headless Shell installed in `.venv`) |
| **`pip check`** | `No broken requirements found.` |
| **Git branch** | `main` |
| **Git commit** | `d20bf95` (`phase 10B.4`, on top of `474767e` `phase 10A`, `3999584` `phase 9.2`, `a245fcb` `phase 9.2`) |
| **Starting `git status`** | Clean (`git status --short` empty) |
| **10B.2/10B.3/10B.4 files present** | `test_phase10b2_slice_optimization.py`, `test_phase10b3_security_false_positives.py`, `test_phase10b4_legal_and_pdf.py`, and all `PHASE_10A/10B_*` docs confirmed present. |

---

## 3. Exact Commands & Results

### Static Checks
```powershell
.\.venv\Scripts\python.exe -m compileall -q app tests scripts server.py   # exit 0
.\.venv\Scripts\python.exe -m pip check                                    # exit 0: No broken requirements found.
```

### Targeted Regression Tests
```powershell
.\.venv\Scripts\python.exe -m pytest tests\test_phase10b2_slice_optimization.py tests\test_phase10b3_security_false_positives.py tests\test_phase10b4_legal_and_pdf.py -v
# -> 22 passed, 1 warning in 3.84s (exit 0)

.\.venv\Scripts\python.exe -m pytest tests\test_phase9_real_pdf.py -v
# -> 5 passed, 1 warning in 1.29s (exit 0)

.\.venv\Scripts\python.exe -m pytest tests\test_phase9_1_sqlite_lifecycle.py -v
# -> 8 passed, 1 warning in 5.24s (exit 0)

.\.venv\Scripts\python.exe -m pytest tests\test_phase9_real_browser.py -v
# -> 2 passed, 1 warning in 22.33s (exit 0)
```
All real-PDF (`pymupdf 1.28.2`) and real-browser (`playwright 1.66.1` Chromium) tests ran **live — zero mocks, zero skips**.

### Full Regression Suite
```powershell
.\.venv\Scripts\python.exe -m pytest -q
# -> 138 passed, 1 warning in 57.24s (exit 0)
```
- **Passed:** `138`
- **Failed:** `0`
- **Skipped:** `0`
- **Warnings:** `1` (pre-existing `StarletteDeprecationWarning: Using httpx with starlette.testclient is deprecated; install httpx2 instead.`)
- **Runtime:** `57.24s` (vs. macOS `14.00s` — expected difference due to Windows Chromium launch and filesystem overhead)

---

## 4. PDF-Specific Windows Verification & Measurements

All 10 synthetic PDF/legal tests in `test_phase10b4_legal_and_pdf.py` passed (`get_text("words")` coordinate extraction, borderless financial tables, negative/parenthesized values like `($45.2M)` and `-121.5%`, empty cells `""`, column ordering, 2-column narrative rejection, multi-page table continuation, page references, 120-page PDF past old 100-page cap, and sub-page `<= 4,000`-char hard chunking).

Additional direct Windows limit, duration, memory (`tracemalloc`), and `/inspect` warning-propagation measurements:

| Probe | Result | Elapsed | Peak Python Alloc | `/inspect` Partial Warning |
| --- | --- | ---: | ---: | --- |
| **260-page PDF (`pdf_max_pages=250`)** | `250` slices (`max_chars=30`), `/inspect` capped to `outline_len=40` | `1,900.6 ms` | `0.28 MB` | `('partial', 'PDF has 260 pages; indexed pages 1-250 (page limit reached).')` |
| **210-page text-dense PDF (`pdf_max_slices=400`)** | `210` slices (`max_chars=37`; stayed under 400 cap) | `7,554.8 ms` | `0.52 MB` | `[]` |
| **30-page PDF (`pdf_max_slices=10`)** | `/inspect` `outline_len=10` | `61.5 ms` | — | `('partial', 'PDF extraction reached slice limit (10 slices); remaining pages omitted.')` |
| **40-page text-dense PDF (`pdf_max_chars=4000`)** | `/inspect` `outline_len=4` | `167.8 ms` | — | `('partial', 'PDF extraction reached character limit (4,000 chars) after 2 of 40 pages.')` |
| **180-page numeric-table PDF (`pdf_max_seconds=0.5`)** | `/inspect` `outline_len=40` | `556.7 ms` | — | `('partial', 'PDF extraction reached time limit (0.5s) after 16 of 180 pages.')` |
| **Real Starbucks 10-Q PDF replay** | **NOT RUN** (`data/cache.db` had `[]` cached URLs; no local `.pdf` fixture on disk) | — | — | Not downloaded per instructions |

*(Note: `app/core/content_extractor.py` clamps `pdf_max_seconds >= 0.5`, `pdf_max_chars >= 4,000`, `pdf_max_slices >= 10`, `pdf_max_pages >= 1`. Default production limits are `250` pages, `600,000` chars, `10.0s`, `400` slices.)*

---

## 5. Security Regression Results

- **Phase 10B.3 suite (`6/6` PASS):** benign UI links, contact schemes, hidden nav/accordions/pricing tabs produce **no** false-positive `injection` warnings; malicious URLs, hidden external anchors, `display:none`, white-on-white CSS, HTML comments, and collapsed tabpanels containing injections are still stripped and flagged; visible injection filter intact.
- **Live SSRF blocking:** `POST /inspect` on `http://127.0.0.1:8841/`, `http://localhost:8841/`, and `http://169.254.169.254/latest/meta-data/` all returned **`403`** with `error.code == "blocked"`.
- **Redirect validation, credential/cookie isolation, and `test_phase9_real_browser` SSRF test:** all **PASS** inside the `138/138` suite.

---

## 6. API Smoke Test (`server.py`, synthetic local fixture)

```text
GET /: 200
GET /health: 200 agent-search/1 Windows 10 (AMD64)
GET /docs: 200
SSRF localhost/127.0.0.1/metadata: PASS (all 403 blocked)
API /find->/inspect->/open: PASS (slices=5, max_slice_chars=2375 <= 4000, caps OK)
API_SMOKE_OK
```

- `agent-search/1` wire contract, field names, types, and response byte caps (`64 KiB` / `64 KiB` / `256 KiB`) unchanged.
- Every opened slice verified `<= 4,000` characters (`max_slice_chars=2375`).
- Local servers stopped cleanly after testing.

---

## 7. Differences from macOS

1. **Test runtime:** `57.24s` on Windows vs. `14.00s` on macOS (same `138 passed, 1 warning`).
2. **Starbucks 10-Q PDF replay:** Verified on macOS from local cached fixture (`139` slices, `62` tables, `max_chars=3,131`); **not present** on this Windows host, so not replayed here.
3. **PyMuPDF stdout notice:** PyMuPDF `1.28.2` emits `Consider using the pymupdf_layout package for a greatly improved page layout analysis.` on first table-layout pass (informational, non-failing).
4. **Cross-platform defaults:** No Windows-specific failures or regressions found.

---

## 8. Strict Compliance Confirmation

- **Application code modified:** **NO** (zero tracked files edited).
- **`.env` modified:** **NO**.
- **Dependencies installed/upgraded:** **NO**.
- **Benchmark quota consumed (`MODE=practice` / `MODE=final` / submission):** **ZERO**.
- **Git history modified (commit/push/reset/stash/discard):** **NO**.
- **Priority 4 started:** **NO** (stopped after generating this report).
