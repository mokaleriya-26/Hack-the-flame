# Phase 10B.4 — Legal Evidence Ranking & Advanced PDF Extraction Report

Date: 2026-12-26
Branch: `main` · Base commit: `474767e` (+ preserved uncommitted Phase 10B.2 & 10B.3 work)
Benchmark quota consumed: **ZERO** (no `MODE=practice`, no `MODE=final`, no commits/pushes)
`.env` modified: **NO** · Priority 4 started: **NO**

---

## 1. Files Changed

- [content_extractor.py](file:///Users/riyamokale/Documents/Riya/Hack%20the%20flame/Hack-the-flame/app/core/content_extractor.py)
  - **Workstream A (Legal holding `/inspect` ranking):**
    - Reused `_LEGAL_HOLDING_RE`, `_NEGATIVE_HOLDING_RE`, and `_PARTY_ARGUMENT_RE` directly from `app.core.evidence_verifier` (zero duplicate contradicting rules).
    - Added legal structural regexes: `_LEGAL_HEADNOTE_HEADING_RE`, `_LEGAL_FACTS_HEADING_RE`, `_LEGAL_DISSENT_CONCUR_HEADING_RE`, `_LEGAL_ARGUMENT_HEADING_RE`, `_LEGAL_REASONING_HEADING_RE`, `_LEGAL_CASE_NAME_RE`, and `_STRICT_LEGAL_CITATION_RE`.
    - Gated legal ranking strictly on genuine legal-opinion markers (`is_legal_doc` = `>= 1` reporter citation or `>= 2` judicial markers) so non-legal pages containing `"holding company"` or `"court"` receive zero legal boost/tag.
    - Fixed two real-world regex bugs caught by our tests:
      1. Prevented `"notice"` (e.g., `"due process notice"`, `"shutoff notice"`) from short-circuiting legal ranking into `_QUERY_RECALL_RE` (`if wants_recall and not is_legal_doc:`).
      2. Fixed `_QUERY_LEGAL_RE` boundary around `v.` (`\bv\.\s+` instead of `\bv\.\b`) and added `"constitutional"`.
    - Ranking adjustments inside `rank_slices()`: judicial holding `+2.4` (limiting/negative holding `+0.5` extra + `[Limiting/Negative Holding]` tag; affirmative `+ [Holding]` tag), reasoning `+0.6`, headnote/syllabus `-1.8` (`[Headnote]`), party-argument-only `-1.6` (`[Party Argument]`), dissent/concurrence `-0.9` (unless queried), facts/background `-0.8` (unless queried), multi-case mismatch penalty `-1.2`. Exact source text in `content` is never modified.
  - **Workstream B (Borderless PDF tables):**
    - Added `_detect_borderless_pdf_tables()` using `pdf_page.get_text("words")` bounding boxes (horizontal gap `>= 10 pt` splits columns, baseline tolerance `<= 4 pt`, `>= 3` aligned rows, numeric/currency/% signal in `>= 50%` of body rows or `>= 3` compact aligned columns, avg cell len `<= 36` chars). Strictly rejects 2-column narrative prose.
    - Preserves currency, negatives/parentheses (`($45.2M)`, `-121.5%`), percentages, units, and empty cells (`""`) — never invents values.
    - Added `_format_pdf_table_chunks()` reusing `<= 30` rows/slice and `<= 4,000` chars/slice with repeated caption + header and page references (`Page N Table M`).
  - **Workstream C (Bounded long-PDF extraction):**
    - Configurable limits on `StructuredContentExtractor.__init__`: `pdf_max_pages=250` (up from `100`), `pdf_max_chars=600_000`, `pdf_max_seconds=10.0`, `pdf_max_slices=400`.
    - Emits explicit `code="partial"` warnings naming which limit was hit and how many pages were processed.
    - Sub-page hard chunking via `_split_lines_preserving_paragraphs()` ensures every PDF slice stays `<= 4,000` chars (`Page N (Part M)`).
    - Consecutive-page identical-header tables labeled `(cont. from p. N-1)`.
    - Preserves encrypted (`login_required`), malformed (`partial`), empty (`other`), and image-only/scanned (`partial`, explicitly noting OCR is not implemented) warnings.
- [test_phase9_real_pdf.py](file:///Users/riyamokale/Documents/Riya/Hack%20the%20flame/Hack-the-flame/tests/test_phase9_real_pdf.py): updated large-PDF boundary test from `105/100` to `260/250`.
- Added [test_phase10b4_legal_and_pdf.py](file:///Users/riyamokale/Documents/Riya/Hack%20the%20flame/Hack-the-flame/tests/test_phase10b4_legal_and_pdf.py) (`10` synthetic tests).

---

## 2. Synthetic vs. Real Fixture Coverage

- **Synthetic tests (`tests/test_phase10b4_legal_and_pdf.py`, 10/10 PASS):**
  - Affirmative holding vs. party argument, headnote, facts, and dissent (`Ortega v. Valley Water District`).
  - Limiting/negative holding buried deep + `DefaultEvidenceVerifier` polarity alignment (`Keller v. Northstar Transit`).
  - Multi-case isolation (`Vance v. Harbor Port` vs. `Diaz v. Metro Airport`).
  - Non-legal `"holding company"` / `"court"` page receives zero legal tags.
  - Borderless PDF financial table with `($45.2M)`, `-121.5%`, and missing cell `""`.
  - Two-column narrative PDF rejected as non-table.
  - Mixed prose + borderless table + multi-page table continuation (`cont. from p. 1`).
  - 120-page PDF discovers Page 112 disclosure past old 100-page limit.
  - Page-count and char-count limits emit explicit `partial` warnings.
  - Sub-page hard chunking keeps tall PDF text `<= 4,000` chars.
- **Real cached PDF fixture (`investor.starbucks.com/files/doc_financials/2023/q2/q223-10q.pdf`, read-only replay):**
  - Extracted **`139` slices (`77` compact sections + `62` structured Markdown financial tables!)**, **`max_chars = 3,131`**, `warnings = []`. *(Previously: coarse whole-page `~6.7 KB` blobs with zero borderless financial tables.)*

---

## 3. Verification Results (macOS `27.2.0 arm64`, Python `3.11.14`)

- `.venv/bin/python -m compileall -q app tests scripts server.py` → **exit code 0**
- `.venv/bin/python -m pip check` → **`No broken requirements found.`**
- `.venv/bin/python -m pytest -q` → **`138 passed, 1 warning in 14.00s`** (`128` prior + `10` new Phase 10B.4 tests; pre-existing `StarletteDeprecationWarning`)
  - Real Playwright (`2/2`), real PyMuPDF (`5/5`), SQLite lifecycle/concurrency (`8/8`), Phase 10B.2 (`6/6`), Phase 10B.3 (`6/6`), Phase 10B.4 (`10/10`) all **PASS**.
- **Live macOS smoke test (`127.0.0.1:8792`):**
  - `POST /find` → `200` (`results=10`)
  - `POST /inspect` `https://example.com/` → `200` (`slices=1`)
  - `POST /open` `slice_id="overview"` → `200` (`content_len=156`)
  - SSRF `/inspect` `http://127.0.0.1:8792/` → **`403 blocked`**
- **API contract:** `agent-search/1` request/response fields, caps (`64 KiB` / `64 KiB` / `256 KiB`), and `POST /open` wire schema completely unchanged.

---

## 4. Windows 10/11 Verification Status

**PENDING** (implemented and verified on macOS `arm64`; Windows runtime not accessible from this host). Run on Windows 10/11 to verify combined Phases 10B.2–10B.4:

```powershell
.\.venv\Scripts\python.exe -m compileall -q app tests scripts server.py
.\.venv\Scripts\python.exe -m pip check
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m pytest tests\test_phase10b2_slice_optimization.py tests\test_phase10b3_security_false_positives.py tests\test_phase10b4_legal_and_pdf.py -v
```

*(Note: verify PyMuPDF `get_text("words")` speed and memory on Windows NTFS with a large PDF; coordinate ordering is OS-independent.)*

---

## 5. Remaining Limitations & Confirmations

- **Limitations:**
  1. Scanned/image-only PDFs remain unsupported for OCR (emit honest `partial` warning).
  2. Complex rotated or deeply nested multi-line borderless PDF cells may fall back to prose text rather than misleading table formatting.
  3. Because official `POST /open` has no `query` field, legal-holding precision lives in `/inspect` outline ranking + title cues (`[Holding]`, `[Limiting/Negative Holding]`, `[Headnote]`, `[Party Argument]`).
  4. Priority 4 (search authority, spam/mirror filtering, expanded role profiles, multi-hop) and Priority 5 (auth/dynamic verification) have not started.
- **Confirmations:** `.env` untouched · benchmark quota consumed: **ZERO** · no commits or pushes made.

*Stopped after Phase 10B.4 as instructed.*
