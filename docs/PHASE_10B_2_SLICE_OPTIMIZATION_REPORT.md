# Phase 10B.2 — Slice Hard-Chunking, Table Row-Chunking & Compact Outlines Report

Date: 2026-12-26
Branch: `main` · Base commit: `474767e` (`phase 10A`)
Benchmark quota consumed: **ZERO** (no `MODE=practice`, no `MODE=final`, no commits/pushes)
Priority 2 security-filter edits: **Deferred** (none made in this phase)

---

## 1. Files & Functions Changed

- [content_extractor.py](file:///Users/riyamokale/Documents/Riya/Hack%20the%20flame/Hack-the-flame/app/core/content_extractor.py)
  - Constants: added `_HARD_MAX_SLICE_CHARS = 4000`, `_DEFAULT_COMPACT_OUTLINE_K = 24`, `_SENTENCE_BOUNDARY_RE`, lowered `_MAX_TABLE_ROWS_PER_SLICE` (`40 → 30`).
  - `_split_oversized_text()` (new): sentence → word → UTF-8 codepoint splitting (Latin & CJK punctuation), zero dropped characters, strictly `<= min(max_chars, hard_max)`.
  - `_split_lines_preserving_paragraphs()`: expands oversized single lines before paragraph packing.
  - `_expand_tr_list_to_grid()` (new) & `_extract_table_chunks()`: resolves `rowspan`/`colspan` into a 2D grid, repeats `caption` + **all** `thead` rows in every chunk, keeps small tables intact, never splits ordinary rows, and safely splits a single row only when that single row alone exceeds `4,000` chars.
  - `emit_slice()`: hard invariant auto-splitting any `kind="section"` slice `> 4,000` chars (covering sections, cards, replies, reviews).
  - Leaf `review`/`reply` guard + `_NON_USER_REVIEW_RE`: prevents containers/headings like `financial-review`, `annual-review`, `peer-review`, etc. (or blocks with headings, tables, or `> 8,000` chars) from collapsing into `[User Review]` cards.
  - `_extract_html()` fallback path: routes oversized fallback text through `_split_oversized_text()`.
  - `rank_slices(..., max_outline=None, compact=False)`: when `compact=True`, selects a diverse top-K outline (default `24`, expanding up to `40` when strongly relevant), skips boilerplate headings, and preserves top relevant `table` and `chart` slices.
- [page_cache.py](file:///Users/riyamokale/Documents/Riya/Hack%20the%20flame/Hack-the-flame/app/utils/page_cache.py)
  - Added additive `page_warnings` table with `set_page_warnings()` / `get_page_warnings()` (preserving `sqlite_init_lock`, `busy_timeout=5000`, `closing`).
  - `get_slice()` merges deduplicated `page_warnings` with slice-level warnings (preserving legacy `slice_cache` rows).
- [inspect_service.py](file:///Users/riyamokale/Documents/Riya/Hack%20the%20flame/Hack-the-flame/app/services/inspect_service.py)
  - Added `compact_outline_limit: int = 24`.
  - Stores page-level warnings **once** via `set_page_warnings()` and only slice-specific `s.warnings` in `slice_cache`.
  - Calls `rank_slices(..., max_outline=self.compact_outline_limit, compact=True)`.
- [test_phase4_inspect_open.py](file:///Users/riyamokale/Documents/Riya/Hack%20the%20flame/Hack-the-flame/tests/test_phase4_inspect_open.py)
  - Updated huge-fixture assertion to verify hard-chunking (`>= 2` slices, opened slice `<= 4,000` chars, under `256 KiB`).
- Added [test_phase10b2_slice_optimization.py](file:///Users/riyamokale/Documents/Riya/Hack%20the%20flame/Hack-the-flame/tests/test_phase10b2_slice_optimization.py) (`6` regression tests).

---

## 2. Before / After Measurements (Real Cached Public Pages in `data/cache.db`)

| Cached URL | Old Slices | New Total / Returned | Old Max Slice Chars | New Max Slice Chars | Old Outline Bytes | New Outline Bytes | Top Ranked Slice |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| `microsoft.com/investor/reports/ar23` | 23 | 220 / **40** | **`207,129`** | **`2,766`** (`-98.7%`) | `2,556 B` | `5,962 B` | `Financial Review > SHARE REPURCHASES AND DIVIDENDS (Table)` *(no longer `[User Review]`!)* |
| `aws.amazon.com/lambda/pricing` | 22 | 45 / **29** | **`44,565`** | **`2,398`** (`-94.6%`) | `2,058 B` | `3,256 B` | `AWS Lambda pricing > Overview (Part 5)` |
| `en.wikipedia.org/wiki/Japan_at_the_2004_Summer_Olympics` | 155 | 171 / **15** | `3,249` | `3,996` (`<= 4,000`) | **`20,804 B`** | **`2,054 B`** (`-90.1%`) | `Japan at the 2004 Summer Olympics > Medalists (Table)` |

*(All `outline` responses stay far under the `65,536 B` contract cap, and every single slice across all 3 pages is `<= 4,000` chars!)*

---

## 3. Verification Results

- **macOS (`27.2.0 arm64`, Python `3.11.14`):**
  - `.venv/bin/python -m compileall -q app tests scripts server.py` → **exit code 0**
  - `.venv/bin/python -m pip check` → **`No broken requirements found.`**
  - `.venv/bin/python -m pytest -q` → **`122 passed, 1 warning in 12.78s`** (`116` baseline + `6` new Phase 10B.2 tests; pre-existing `StarletteDeprecationWarning`)
  - Real Playwright (`2/2`), real PyMuPDF (`5/5`), SQLite lifecycle/concurrency (`8/8`), and contract tests all **PASS**.
- **Windows 10/11:** **PENDING** (not executed on Windows during this phase).

---

## 4. Git Status & Known Limitations

- **Modified:** `app/core/content_extractor.py`, `app/services/inspect_service.py`, `app/utils/page_cache.py`, `tests/test_phase4_inspect_open.py`
- **Untracked:** `docs/PHASE_10B_1_BENCHMARK_FAILURE_ANALYSIS.md`, `docs/PHASE_10B_2_SLICE_OPTIMIZATION_REPORT.md`, `tests/test_phase10b2_slice_optimization.py`
- **No commits or pushes made.** `.env` untouched.
- **Known limitations (addressed in subsequent priorities):**
  1. Priority 2 false-positive `injection` warnings (`42.9%` of cached pages) were intentionally **not** modified in this phase.
  2. PDF pages are not yet sub-page chunked or borderless-table parsed (Priority 3).
  3. `/inspect` legal-holding sentence scoring (for `POST /open` lacking `query`) is Priority 3.
  4. Search authority, spam/mirror filtering, and expanded role profiles are Priority 4.
  5. Live benchmark score impact cannot be claimed until the next authorized `MODE=practice` run.

*Stopped after Phase 10B.2 as instructed. Awaiting approval before Priority 2.*
