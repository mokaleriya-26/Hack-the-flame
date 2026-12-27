"""Structured HTML, table, chart, PDF, and text slicing into compact addressable slices."""

from __future__ import annotations

import hashlib
import json
import math
import re
import time
from dataclasses import dataclass, field
from typing import Protocol

from bs4 import BeautifulSoup, Comment, NavigableString, Tag

from app.api.schemas import (
    ExtractedContent,
    PageOutline,
    SliceKind,
    SliceSummary,
    SourceMetadata,
    WarningItem,
)
from app.core.evidence_verifier import (
    _LEGAL_HOLDING_RE,
    _NEGATIVE_HOLDING_RE,
    _PARTY_ARGUMENT_RE,
)
from app.core.freshness_checker import extract_iso_date
from app.core.ranking_engine import BM25Scorer
from app.core.security_filter import (
    PromptInjectionFilter,
    detect_injection_labels,
    inspect_suspicious_links_in_html,
    is_deceptive_hidden_style,
    is_hidden_html_style,
)
from app.core.webpage_fetcher import FetchedPage
from app.utils.limits import estimate_tokens
from app.utils.url_utils import normalize_url

_SLUG_RE = re.compile(r"[^a-z0-9]+")
_TOKEN_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._§$-]*")
_WS_RE = re.compile(r"\s+")
_MAX_SLICE_ID_LEN = 200
_MAX_SECTION_CHARS = 2400
_HARD_MAX_SLICE_CHARS = 4000
_MAX_TABLE_ROWS_PER_SLICE = 30
_MAX_TABLE_CHARS_PER_SLICE = 4000
_DEFAULT_COMPACT_OUTLINE_K = 12
_SENTENCE_BOUNDARY_RE = re.compile(r"(?<=[.!?。！？])\s+")

_STOPWORDS = frozenset(
    {
        "a", "an", "the", "and", "or", "but", "in", "on", "at", "to", "for",
        "of", "with", "by", "from", "as", "is", "are", "was", "were", "be",
        "been", "being", "have", "has", "had", "do", "does", "did", "what",
        "which", "who", "whom", "whose", "where", "when", "why", "how", "that",
        "this", "these", "those", "it", "its", "can", "may", "will", "should",
        "would", "could", "about", "into", "over", "after", "before", "between",
    }
)

_BOILERPLATE_HEADING_RE = re.compile(
    r"\b(article\s+sources|sources|references|bibliography|further\s+reading|"
    r"related\s+(?:articles?|posts?|topics?|links?|reading|content)|see\s+also|"
    r"about\s+the\s+author|author\s+bio|contributor|posted\s+by|written\s+by|table\s+of\s+contents|"
    r"share\s+this|why\s+does\s+it\s+matter|cookie\s+(?:policy|settings)|newsletter|subscribe|"
    r"follow\s+us|disclaimer|copyright|legal\s+notice\s+footer|more\s+from|"
    r"what\s+next|fine\s+print|we'?re\s+sorry|real\s+learning\s+for|"
    r"get\s+started|ready\s+to\s+get\s+started|book\s+a\s+demo|contact\s+sales|sign\s+up|"
    r"case\s+snapshot|frequently\s+asked\s+questions|faq|recommended\s+reading)\b",
    re.IGNORECASE,
)
_QUERY_FIN_STMT_RE = re.compile(
    r"\b(balance\s+sheet|income\s+statement|cash\s+flow|operations|revenue|net\s+income|"
    r"assets|inventory|liabilities|equity|consolidated|10[- ]?k|10[- ]?q|annual\s+report)\b",
    re.IGNORECASE,
)
_FIN_STMT_SLICE_RE = re.compile(
    r"\b(consolidated\s+(?:balance\s+sheet|statements?|income)|balance\s+sheets?|"
    r"statements?\s+of\s+(?:operations|income|cash\s+flows?)|income\s+statements?)\b",
    re.IGNORECASE,
)
_ACCOUNTING_POLICY_SLICE_RE = re.compile(
    r"\b(note\s+1\b|accounting\s+policies|basis\s+of\s+presentation|recently\s+issued\s+accounting)\b",
    re.IGNORECASE,
)
_FIN_TOC_TABLE_RE = re.compile(
    r"\b(?:index\s+to\s+(?:consolidated\s+)?financial\s+statements|table\s+of\s+contents)\b",
    re.IGNORECASE,
)
_FIN_NUMERIC_AMOUNT_RE = re.compile(r"(?:[$€£¥]\s*\d|\b\d{1,3}(?:,\d{3})+\b|\(\s*\d{1,3}(?:,\d{3})+\s*\))")
_CURRENCY_SYMBOL_ONLY_RE = re.compile(r"^[$€£¥]$")
_PCT_OR_CLOSE_ONLY_RE = re.compile(r"^[%)\]]+$")
_OPEN_PAREN_ONLY_RE = re.compile(r"^[\(\[]+$")
_QUERY_REVIEW_RE = re.compile(r"\b(reviews?|ratings?|testimonials?|customers?\s+say|feedback|complaints?)\b", re.IGNORECASE)
_YEAR_4_RE = re.compile(r"\b(19\d{2}|20\d{2})\b")

# Structured evidence detectors (query-conditioned boost only — never blind number boosting).
_CURRENCY_RE = re.compile(r"(?:[$€£¥]\s?\d[\d,]*(?:\.\d+)?|\b\d[\d,]*(?:\.\d+)?\s*(?:usd|eur|gbp|dollars?)\b)", re.IGNORECASE)
_PERCENT_RE = re.compile(r"\b\d+(?:\.\d+)?\s*%")
_MEASUREMENT_RE = re.compile(
    r"\b\d[\d,]*(?:\.\d+)?\s*(?:ms|s|sec|seconds?|min|minutes?|hours?|days?|kb|mb|gb|tb|mib|gib|"
    r"req/s|rps|qps|ops/s|jobs?/day|jobs?/s|requests?/month|requests?/day|cpu|vcpu|ram|lb|lbs|oz|kg|g|ml)\b",
    re.IGNORECASE,
)
_BENCHMARK_CUE_RE = re.compile(
    r"\b(p50|p95|p99|latency|throughput|benchmark|measured|workload|methodology|hardware|duration|memory|cpu)\b",
    re.IGNORECASE,
)
_LOT_BATCH_RE = re.compile(r"\b(?:lot|batch|sku|serial|model|code|range)\s*(?:#|no\.?|number|id)?\s*[:\-]?\s*[A-Z0-9][A-Z0-9\-/]{2,}\b", re.IGNORECASE)
_DATE_EVIDENCE_RE = re.compile(
    r"\b(?:\d{4}-\d{2}-\d{2}|(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\s+\d{1,2},?\s+\d{4}|"
    r"\d{1,2}\s+(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\s+\d{4})\b",
    re.IGNORECASE,
)
_LEGAL_CITATION_RE = re.compile(
    r"(?:\b\d+\s+F\.\s*(?:2d|3d|4th)\s+\d+\b|\b\d+\s+U\.S\.\s+\d+\b|\b\d+\s+S\.\s*Ct\.\s+\d+\b|"
    r"§\s*\d+[a-z0-9.\-]*|\b(?:section|sec\.|art\.|article)\s+\d+[a-z0-9.\-]*\b|"
    r"\b(?:fifth|first|fourth|sixth|eighth|fourteenth)\s+amendment\b|"
    r"\b(?:held\s+that|we\s+hold|holding|concluded\s+that|due\s+process|affirmed|reversed|remanded)\b)",
    re.IGNORECASE,
)

# Semantic container classification (strictly provenance labeling; wire SliceKind stays section|table|chart).
_REVIEW_CLASS_RE = re.compile(r"(?:^|[\s_-])(?:review|reviews|customer-review|user-review|testimonial|rating)(?:$|[\s_-])", re.IGNORECASE)
_REPLY_CLASS_RE = re.compile(r"(?:^|[\s_-])(?:reply|replies|forum-post|comment|post-body|topic-post|topic-reply|answer)(?:$|[\s_-])", re.IGNORECASE)
_NOTICE_CLASS_RE = re.compile(r"(?:^|[\s_-])(?:recall|safety-notice|notice|advisory|bulletin|alert-notice|official-notice)(?:$|[\s_-])", re.IGNORECASE)

_QUERY_QUANT_RE = re.compile(
    r"\b(price|pricing|cost|fee|plan|paid|charge|billing|monthly|overage|limit|limits|"
    r"memory|cpu|timeout|quota|benchmark|measured|throughput|latency|queue|jobs|performance|compare)\b",
    re.IGNORECASE,
)
_LEGAL_HOLDING_HEADING_RE = re.compile(
    r"\b(?:holding|disposition|judgment|ruling|majority\s+opinion|opinion\s+of\s+the\s+court|decision|conclusion)\b",
    re.IGNORECASE,
)
_LEGAL_REASONING_HEADING_RE = re.compile(r"\b(?:discussion|analysis|reasoning|opinion|application)\b", re.IGNORECASE)
_LEGAL_HEADNOTE_HEADING_RE = re.compile(
    r"\b(?:headnotes?|editorial\s+summar(?:y|ies)|case\s+summary|syllabus|digest|notes\s+of\s+decisions|keycite|abstract)\b",
    re.IGNORECASE,
)
_LEGAL_FACTS_HEADING_RE = re.compile(
    r"\b(?:facts|background|procedural\s+history|statement\s+of\s+facts|prior\s+proceedings|factual\s+background)\b",
    re.IGNORECASE,
)
_LEGAL_DISSENT_CONCUR_HEADING_RE = re.compile(r"\b(?:dissent(?:ing)?|concur(?:ring|rence)?)\b", re.IGNORECASE)
_LEGAL_ARGUMENT_HEADING_RE = re.compile(
    r"\b(?:party\s+arguments?|arguments?\s+of\s+counsel|contentions?|appellant'?s?\s+argument|petitioner'?s?\s+argument|respondent'?s?\s+argument)\b",
    re.IGNORECASE,
)
_LEGAL_CASE_NAME_RE = re.compile(r"\b([A-Z][A-Za-z'’-]+(?:\s+[A-Z][A-Za-z'’-]+){0,2}\s+v\.\s+[A-Z][A-Za-z'’-]+(?:\s+[A-Z][A-Za-z'’-]+){0,2})\b")
_STRICT_LEGAL_CITATION_RE = re.compile(
    r"(?:\b\d+\s+F\.\s*(?:2d|3d|4th|Supp\.\s*(?:2d|3d)?)\s+\d+\b|\b\d+\s+U\.S\.\s+\d+\b|\b\d+\s+S\.\s*Ct\.\s+\d+\b|\b\d+\s+L\.\s*Ed\.\s*(?:2d)?\s+\d+\b)",
    re.IGNORECASE,
)
_NUMERIC_CELL_RE = re.compile(r"^\s*[\(\-+$€£¥]?\s*\d[\d,]*(?:\.\d+)?\s*(?:%|usd|eur|gbp|k|m|b|bn|mm)?\s*[\)]?\s*$", re.IGNORECASE)
_DEFAULT_PDF_MAX_PAGES = 250
_DEFAULT_PDF_MAX_CHARS = 600_000
_DEFAULT_PDF_MAX_SECONDS = 10.0
_DEFAULT_PDF_MAX_SLICES = 400
_QUERY_LEGAL_RE = re.compile(
    r"(?:\bv\.\s+|\b(?:case|court|holding|claim|amendment|statute|opinion|ruling|decision|citation|law|section|sentence|back|support|constitutional)\b)",
    re.IGNORECASE,
)
_QUERY_RECALL_RE = re.compile(
    r"\b(recall|recalled|safety|notice|lot|batch|affected|manufacturer|corrective|contamination|defect)\b",
    re.IGNORECASE,
)
_QUERY_DATE_RE = re.compile(r"\b(date|deadline|effective|when|amended|suspended|updated|schedule|year|month|day)\b", re.IGNORECASE)
_QUERY_TABLE_RE = re.compile(r"\b(table|schedule|pricing|cost|limits?|benchmark|comparison|register|rate|rates|chart)\b", re.IGNORECASE)


@dataclass(slots=True)
class ExtractedSlice:
    """Internal addressable slice holding content prior to response shaping."""

    slice_id: str
    kind: SliceKind
    title: str
    content: str
    tokens: int
    date: str | None = None
    warnings: list[WarningItem] = field(default_factory=list)
    provenance: str = "content"  # "content" | "notice" | "review" | "reply" | "table" | "chart"


class ContentExtractor(Protocol):
    """Contract for turning raw HTML/PDF/text into compact addressable slices."""

    def build_outline(self, page: FetchedPage, query: str) -> PageOutline:
        """Extract up to 200 addressable slices relevant to `query`."""
        ...

    def extract_slice(self, page: FetchedPage, slice_id: str) -> ExtractedContent | None:
        """Return the requested slice by ID, or `None` if it does not exist."""
        ...


def _slugify(text: str, fallback: str = "section") -> str:
    slug = _SLUG_RE.sub("-", (text or "").lower()).strip("-")
    return (slug[:64] or fallback).strip("-")


def _make_deterministic_slice_id(
    base: str,
    used: set[str],
    *,
    canonical_url: str = "",
    content_sig: str = "",
) -> str:
    """Generate a deterministic, order-independent slice ID (no `len(used)` hashes)."""
    candidate = _slugify(base, "slice")
    if candidate not in used:
        used.add(candidate)
        return candidate[:_MAX_SLICE_ID_LEN]
    digest = hashlib.sha1(f"{canonical_url}|{base}|{content_sig[:160]}".encode("utf-8")).hexdigest()[:8]
    attempt = f"{candidate[:180]}-{digest}"
    if attempt not in used:
        used.add(attempt)
        return attempt[:_MAX_SLICE_ID_LEN]
    idx = 2
    while True:
        numbered = f"{candidate[:175]}-{digest}-{idx}"
        if numbered not in used:
            used.add(numbered)
            return numbered[:_MAX_SLICE_ID_LEN]
        idx += 1


def _expand_tr_list_to_grid_with_spans(
    tr_tags: list[Tag], table: Tag
) -> tuple[list[list[str]], list[list[int]]]:
    """Expand HTML `<tr>` rows into `(grid, span_ids)` resolving `rowspan` and `colspan`.

    Adjacent cells in the same row share the same integer `span_id` if and only if they
    originated from the same HTML cell's `colspan` expansion.
    """
    grid: list[list[str]] = []
    span_grid: list[list[int]] = []
    # Pending rowspan entries: col_idx -> (text, remaining_rows, span_id)
    rowspans: dict[int, tuple[str, int, int]] = {}
    max_cols = 0
    next_span_id = 1

    for tr in tr_tags:
        cells = [
            child
            for child in tr.find_all(["th", "td"])
            if child.find_parent("table") is table
        ]
        if not cells and not rowspans:
            continue

        row: list[str] = []
        srow: list[int] = []
        col_idx = 0

        def _consume_rowspans() -> None:
            nonlocal col_idx
            while col_idx in rowspans:
                text, rem, sid = rowspans[col_idx]
                row.append(text)
                srow.append(sid)
                if rem <= 1:
                    del rowspans[col_idx]
                else:
                    rowspans[col_idx] = (text, rem - 1, sid)
                col_idx += 1

        for cell in cells:
            _consume_rowspans()
            text = _WS_RE.sub(" ", cell.get_text(" ", strip=True)).replace("|", "\\|")
            try:
                colspan = max(1, min(int(cell.get("colspan", 1) or 1), 64))
            except (TypeError, ValueError):
                colspan = 1
            try:
                rowspan = max(1, min(int(cell.get("rowspan", 1) or 1), 200))
            except (TypeError, ValueError):
                rowspan = 1

            sid = next_span_id
            next_span_id += 1
            for _ in range(colspan):
                row.append(text)
                srow.append(sid)
                if rowspan > 1:
                    rowspans[col_idx] = (text, rowspan - 1, sid)
                col_idx += 1

        # Drain trailing active rowspans past the last explicit cell.
        while col_idx in rowspans or (rowspans and col_idx <= max(rowspans.keys())):
            if col_idx in rowspans:
                _consume_rowspans()
            else:
                row.append("")
                srow.append(next_span_id)
                next_span_id += 1
                col_idx += 1

        if any(cell for cell in row):
            grid.append(row)
            span_grid.append(srow)
            max_cols = max(max_cols, len(row))

    padded_grid: list[list[str]] = []
    padded_spans: list[list[int]] = []
    for r, sr in zip(grid, span_grid):
        pad = max_cols - len(r)
        if pad > 0:
            padded_grid.append(r + [""] * pad)
            extra = list(range(next_span_id, next_span_id + pad))
            next_span_id += pad
            padded_spans.append(sr + extra)
        else:
            padded_grid.append(r)
            padded_spans.append(sr)
    return padded_grid, padded_spans


def _expand_tr_list_to_grid(tr_tags: list[Tag], table: Tag) -> list[list[str]]:
    """Expand HTML `<tr>` rows into a 2D grid resolving `rowspan` and `colspan` safely."""
    grid, _ = _expand_tr_list_to_grid_with_spans(tr_tags, table)
    return grid


def _is_blank_or_currency_or_punct(value: str) -> bool:
    v = (value or "").strip()
    return (
        not v
        or bool(_CURRENCY_SYMBOL_ONLY_RE.match(v))
        or bool(_PCT_OR_CLOSE_ONLY_RE.match(v))
        or bool(_OPEN_PAREN_ONLY_RE.match(v))
    )


def _is_prefix_symbol(value: str) -> bool:
    v = (value or "").strip()
    return bool(v) and (bool(_CURRENCY_SYMBOL_ONLY_RE.match(v)) or bool(_OPEN_PAREN_ONLY_RE.match(v)))


def _is_suffix_symbol(value: str) -> bool:
    v = (value or "").strip()
    return bool(v) and bool(_PCT_OR_CLOSE_ONLY_RE.match(v))


def _can_merge_col_pair_forward(
    merged: list[list[str]], spans: list[list[int]], c: int
) -> bool:
    """Return True if column `c` can losslessly merge forward into `c + 1`."""
    saw_evidence = False
    for row, srow in zip(merged, spans):
        left = (row[c] or "").strip()
        right = (row[c + 1] or "").strip()
        if srow[c] == srow[c + 1]:
            if left:
                saw_evidence = True
            continue
        if not left:
            continue
        if _is_prefix_symbol(left) and (not right or bool(re.search(r"\d", right))):
            if right:
                saw_evidence = True
            continue
        return False
    return saw_evidence


def _can_merge_col_pair_backward(
    merged: list[list[str]], spans: list[list[int]], c: int
) -> bool:
    """Return True if column `c` can losslessly merge backward into `c - 1`."""
    saw_evidence = False
    for row, srow in zip(merged, spans):
        left = (row[c - 1] or "").strip()
        right = (row[c] or "").strip()
        if srow[c - 1] == srow[c]:
            if right:
                saw_evidence = True
            continue
        if not right:
            continue
        if _is_suffix_symbol(right) and (not left or bool(re.search(r"\d", left))):
            if left:
                saw_evidence = True
            continue
        return False
    return saw_evidence


def _compress_table_grid(
    grid: list[list[str]],
    span_grid: list[list[int]] | None = None,
    *,
    header_row_count: int = 1,
) -> list[list[str]]:
    """Compress Inline XBRL/layout table bloat without losing any distinct value, sign, or unit.

    1. Removes columns that are completely empty across all rows.
    2. Iteratively merges adjacent columns that are pure colspan pairs or paired with
       standalone currency/open-paren prefix columns (`$`, `(`) or suffix columns (`%`, `)`),
       preserving real multi-subcolumn headers (e.g. `Revenue` over distinct `Q1` / `Q2`).
    3. Deduplicates strictly identical adjacent columns in multi-row tables.
    4. Within non-header rows, replaces consecutive repeated non-numeric colspan labels
       with `""` while keeping column count/alignment intact.
    """
    if not grid:
        return grid
    col_count = max(len(r) for r in grid)
    norm = [r + [""] * (col_count - len(r)) for r in grid]
    if span_grid is None:
        # Fallback: unique span_id per cell (disables colspan-only assumptions).
        spans: list[list[int]] = []
        sid = 1
        for row in norm:
            srow: list[int] = []
            for _ in row:
                srow.append(sid)
                sid += 1
            spans.append(srow)
    else:
        next_sid = max((max(sr) for sr in span_grid if sr), default=0) + 1
        spans = []
        for sr in span_grid:
            pad = col_count - len(sr)
            if pad > 0:
                extra = list(range(next_sid, next_sid + pad))
                next_sid += pad
                spans.append(list(sr) + extra)
            else:
                spans.append(list(sr))

    # 1. Drop completely empty spacer columns.
    non_empty_cols = [c for c in range(col_count) if any((row[c] or "").strip() for row in norm)]
    if not non_empty_cols:
        return []
    merged = [[row[c] for c in non_empty_cols] for row in norm]
    spans = [[srow[c] for c in non_empty_cols] for srow in spans]

    # 2. Fixed-point lossless merge of colspan pairs and currency/paren/percent spacer columns.
    changed = True
    while changed and len(merged[0]) > 1:
        changed = False
        c = 0
        while c < (len(merged[0]) - 1):
            if _can_merge_col_pair_forward(merged, spans, c):
                for row, srow in zip(merged, spans):
                    left = (row[c] or "").strip()
                    right = (row[c + 1] or "").strip()
                    if srow[c] == srow[c + 1]:
                        row[c + 1] = right
                    elif left and right and _is_prefix_symbol(left):
                        row[c + 1] = f"{left}{right}"
                    elif left and not right:
                        row[c + 1] = left
                    # Keep the span_id of the surviving target cell so further merges still detect
                    # genuine parent colspan groups across the collapsed pair.
                    row.pop(c)
                    srow.pop(c)
                changed = True
                continue
            c += 1

        c = 1
        while c < len(merged[0]):
            if _can_merge_col_pair_backward(merged, spans, c):
                for row, srow in zip(merged, spans):
                    left = (row[c - 1] or "").strip()
                    right = (row[c] or "").strip()
                    if srow[c - 1] == srow[c]:
                        row[c - 1] = left
                    elif left and right and _is_suffix_symbol(right):
                        row[c - 1] = f"{left}{right}"
                    elif right and not left:
                        row[c - 1] = right
                    row.pop(c)
                    srow.pop(c)
                changed = True
                continue
            c += 1

    # 3. Drop strictly identical adjacent columns (same value in EVERY row).
    #    Requires >= 2 rows (or matching span_id) so distinct equal values in a 1-row table survive.
    if len(merged[0]) > 1:
        keep_cols = [0]
        for col_idx in range(1, len(merged[0])):
            prev_idx = keep_cols[-1]
            same_values = all(
                (row[col_idx] or "").strip() == (row[prev_idx] or "").strip()
                for row in merged
            )
            same_span = all(
                srow[col_idx] == srow[prev_idx]
                for srow in spans
            )
            if same_values and (same_span or len(merged) >= 2):
                continue
            keep_cols.append(col_idx)
        merged = [[row[k] for k in keep_cols] for row in merged]
        spans = [[srow[k] for k in keep_cols] for srow in spans]

    # 4. Within non-header rows, blank consecutive duplicate non-numeric labels (keeps alignment!).
    #    Skips header rows so multi-subcolumn headers (`| Revenue | Revenue |` over `Q1 | Q2`) stay intact.
    for r_idx, row in enumerate(merged):
        if r_idx < header_row_count:
            continue
        prev_label = ""
        for idx, val in enumerate(row):
            cur = (val or "").strip()
            if not cur:
                prev_label = ""
                continue
            is_numeric_like = bool(re.search(r"\d", cur)) or _is_blank_or_currency_or_punct(cur)
            if not is_numeric_like and len(cur) >= 3 and cur.lower() == prev_label:
                row[idx] = ""
            else:
                prev_label = cur.lower() if (not is_numeric_like and len(cur) >= 3) else ""

    return merged


def _extract_table_chunks(table: Tag) -> tuple[str, list[tuple[str, str]]]:
    """Convert an HTML `<table>` into compact Markdown chunk(s) with repeated headers.

    Resolves `rowspan`/`colspan`, preserves numbers/units/dates/negatives, never splits
    an ordinary row across chunks, and bounds even wide/huge tables cleanly.
    """
    caption_el = table.find("caption", recursive=False) or table.find("caption")
    caption = _WS_RE.sub(" ", caption_el.get_text(" ", strip=True)) if caption_el else ""

    thead_trs: list[Tag] = []
    body_trs: list[Tag] = []

    thead = table.find("thead", recursive=False)
    if thead is not None:
        for tr in thead.find_all("tr"):
            if tr.find_parent("table") is table:
                thead_trs.append(tr)

    for section in table.find_all(["tbody", "tfoot"], recursive=False):
        for tr in section.find_all("tr"):
            if tr.find_parent("table") is table:
                body_trs.append(tr)

    if not thead_trs and not body_trs:
        for tr in table.find_all("tr"):
            if tr.find_parent("table") is table:
                body_trs.append(tr)

    all_trs = thead_trs + body_trs
    if not all_trs:
        return caption, []

    grid, span_grid = _expand_tr_list_to_grid_with_spans(all_trs, table)
    if not grid:
        return caption, []

    if thead_trs:
        raw_header_row_count = len(_expand_tr_list_to_grid(thead_trs, table))
    else:
        leading_th_trs: list[Tag] = []
        for tr in body_trs[:3]:
            cells = [c for c in tr.find_all(["th", "td"], recursive=False)]
            if cells and all(c.name == "th" for c in cells):
                leading_th_trs.append(tr)
            else:
                break
        if leading_th_trs and len(leading_th_trs) < len(body_trs):
            raw_header_row_count = len(_expand_tr_list_to_grid(leading_th_trs, table))
        else:
            raw_header_row_count = 1
    grid = _compress_table_grid(grid, span_grid, header_row_count=raw_header_row_count)
    if not grid:
        return caption, []

    header_row_count = min(raw_header_row_count, len(grid))
    col_count = max(len(r) for r in grid)

    header_rows = grid[:header_row_count]
    data_rows = grid[header_row_count:]

    header_md_lines = ["| " + " | ".join(r) + " |" for r in header_rows]
    sep_line = "| " + " | ".join(["---"] * col_count) + " |"
    header_block_lines = header_md_lines[:1] + [sep_line] + header_md_lines[1:]
    header_prefix = (caption + "\n" if caption else "") + "\n".join(header_block_lines)

    formatted_data = ["| " + " | ".join(r) + " |" for r in data_rows]
    if not formatted_data:
        if len(header_prefix) <= _MAX_TABLE_CHARS_PER_SLICE:
            return caption, [("", header_prefix)]
        parts = _split_oversized_text(
            header_prefix,
            max_chars=_MAX_SECTION_CHARS,
            hard_max=_HARD_MAX_SLICE_CHARS,
        )
        return caption, [(f"(Part {i})", p) for i, p in enumerate(parts, start=1)]

    chunks: list[tuple[str, str]] = []
    current_lines: list[str] = []
    base_len = len(header_prefix) + 1
    current_chars = base_len
    start_row = 1

    for idx, row_line in enumerate(formatted_data, start=1):
        would_exceed = (
            current_lines
            and (
                len(current_lines) >= _MAX_TABLE_ROWS_PER_SLICE
                or current_chars + len(row_line) + 1 > _MAX_TABLE_CHARS_PER_SLICE
            )
        )
        if would_exceed:
            suffix = f"(Rows {start_row}-{idx - 1})"
            body = header_prefix + "\n" + "\n".join(current_lines)
            chunks.append((suffix, body))
            current_lines = []
            current_chars = base_len
            start_row = idx

        # Only split a single row when that single row alone exceeds the hard char budget.
        if not current_lines and base_len + len(row_line) + 1 > _MAX_TABLE_CHARS_PER_SLICE:
            avail = max(400, _MAX_TABLE_CHARS_PER_SLICE - base_len - 1)
            row_parts = _split_oversized_text(row_line, max_chars=avail, hard_max=avail)
            for p_idx, part in enumerate(row_parts, start=1):
                suffix = f"(Row {idx} Part {p_idx})"
                chunks.append((suffix, header_prefix + "\n" + part))
            start_row = idx + 1
            continue

        current_lines.append(row_line)
        current_chars += len(row_line) + 1

    if current_lines:
        suffix = f"(Rows {start_row}-{len(formatted_data)})" if chunks else ""
        body = header_prefix + "\n" + "\n".join(current_lines)
        chunks.append((suffix, body))

    return caption, chunks


def _extract_chart_info(element: Tag) -> tuple[str, str] | None:
    """Extract caption, labels, and available values from chart-like elements."""
    title = ""
    parts: list[str] = []

    if element.name == "figure":
        figcaption = element.find("figcaption")
        if figcaption:
            title = figcaption.get_text(" ", strip=True)
        has_chart_child = (
            element.find("canvas") is not None
            or element.find("svg") is not None
            or element.has_attr("data-chart")
            or "chart" in " ".join(element.get("class", [])).lower()
            or "graph" in (title.lower() + " " + " ".join(element.get("class", [])).lower())
            or "chart" in title.lower()
        )
        if not has_chart_child:
            return None

    aria_label = str(element.get("aria-label", "")).strip()
    if aria_label and not title:
        title = aria_label

    if element.name == "svg":
        svg_title = element.find("title")
        svg_desc = element.find("desc")
        if svg_title and not title:
            title = svg_title.get_text(" ", strip=True)
        if svg_desc:
            parts.append(svg_desc.get_text(" ", strip=True))
        texts = [t.get_text(" ", strip=True) for t in element.find_all("text")]
        texts = [t for t in texts if t]
        if texts:
            parts.append("Labels/values: " + ", ".join(texts[:80]))
    else:
        nested_svg = element.find("svg")
        if nested_svg:
            svg_title = nested_svg.find("title")
            if svg_title and not title:
                title = svg_title.get_text(" ", strip=True)
            svg_desc = nested_svg.find("desc")
            if svg_desc:
                parts.append(svg_desc.get_text(" ", strip=True))
            texts = [t.get_text(" ", strip=True) for t in nested_svg.find_all("text")]
            texts = [t for t in texts if t]
            if texts:
                parts.append("Labels/values: " + ", ".join(texts[:80]))

    for attr in ("data-chart", "data-values", "data-labels", "data-series"):
        raw = element.get(attr)
        if not raw:
            continue
        raw_str = str(raw).strip()
        if raw_str.startswith(("{", "[")):
            try:
                parsed = json.loads(raw_str)
                parts.append(f"{attr}: {json.dumps(parsed, ensure_ascii=False)[:2000]}")
                continue
            except Exception:
                pass
        parts.append(f"{attr}: {raw_str[:1000]}")

    if element.name == "canvas" and not parts and not title:
        title = str(element.get("id", "")).strip() or "Embedded chart canvas"
        parts.append("Interactive canvas chart detected (no static text series exposed).")

    if element.name not in {"svg", "canvas"}:
        body_text = _WS_RE.sub(" ", element.get_text(" ", strip=True)).strip()
        if body_text and body_text != title and body_text not in " ".join(parts):
            parts.append(body_text[:1500])

    content = "\n".join(p for p in parts if p).strip()
    if not title and not content:
        return None
    if not title:
        title = "Chart"
    if not content:
        content = title
    return title[:200], content


def _extract_meta_date(soup: BeautifulSoup, last_modified: str | None) -> str | None:
    """Extract publication/effective date from HTML meta tags, JSON-LD, `<time>`, or headers."""
    meta_selectors = [
        ("meta", {"property": "article:published_time"}),
        ("meta", {"property": "article:modified_time"}),
        ("meta", {"name": "date"}),
        ("meta", {"name": "pubdate"}),
        ("meta", {"name": "publish_date"}),
        ("meta", {"name": "dc.date"}),
        ("meta", {"name": "last-modified"}),
        ("meta", {"itemprop": "datePublished"}),
        ("meta", {"itemprop": "dateModified"}),
    ]
    for tag_name, attrs in meta_selectors:
        el = soup.find(tag_name, attrs=attrs)
        if el and el.get("content"):
            parsed = extract_iso_date(str(el.get("content")))
            if parsed:
                return parsed

    for script in soup.find_all("script", attrs={"type": re.compile(r"ld\+json", re.I)}):
        raw = script.string or ""
        if "datePublished" in raw or "dateModified" in raw:
            parsed = extract_iso_date(raw)
            if parsed:
                return parsed

    time_el = soup.find("time")
    if time_el:
        raw = str(time_el.get("datetime", "")).strip() or time_el.get_text(" ", strip=True)
        parsed = extract_iso_date(raw)
        if parsed:
            return parsed

    return extract_iso_date(last_modified)


def _strip_hidden_and_boilerplate(soup: BeautifulSoup) -> tuple[bool, list[str]]:
    """Strip unsafe/hidden nodes and boilerplate while reporting genuine prompt injections.

    Separates removal from warning classification: benign hidden UI (collapsed menus,
    decorative icons) is removed silently without emitting `injection` warnings, while
    safe collapsed tabs/accordions (`role="tabpanel"`, `<details>`) without injection
    text are preserved. All genuine hidden/comment/deceptive prompt injections are
    stripped AND flagged.
    """
    injection_found = False
    injection_notes: list[str] = []

    for comment in list(soup.find_all(string=lambda s: isinstance(s, Comment))):
        hits = detect_injection_labels(str(comment))
        if hits:
            injection_found = True
            injection_notes.extend(hits)
        comment.extract()

    for tag in list(soup.find_all(["script", "style", "noscript", "iframe", "template"])):
        if tag.name in {"iframe", "template"}:
            inner_txt = " ".join(
                filter(None, [str(tag.get("srcdoc", "")), tag.get_text(" ", strip=True)])
            )
            hits = detect_injection_labels(inner_txt)
            if hits:
                injection_found = True
                injection_notes.extend(hits)
        tag.decompose()

    for meta in list(soup.find_all("meta")):
        m_content = str(meta.get("content", "")).strip()
        if m_content:
            hits = detect_injection_labels(m_content)
            if hits:
                injection_found = True
                injection_notes.extend(hits)
                meta.decompose()

    for tag in list(soup.find_all(True)):
        if not isinstance(tag, Tag) or tag.attrs is None:
            continue
        style = str(tag.get("style", ""))
        deceptive = is_deceptive_hidden_style(style)
        is_hidden = (
            tag.has_attr("hidden")
            or str(tag.get("aria-hidden", "")).lower() == "true"
            or is_hidden_html_style(style)
        )
        if not is_hidden:
            continue

        hidden_text = tag.get_text(" ", strip=True)
        hits = detect_injection_labels(hidden_text)
        if hits:
            injection_found = True
            injection_notes.extend(hits)
            tag.decompose()
            continue

        # Deceptive CSS hiding (white-on-white, zero font/opacity, off-screen) is always stripped.
        if deceptive:
            if hidden_text and len(hidden_text) >= 12:
                # Flag deceptive hidden text only if it's non-trivial stealth text outside nav/button chrome.
                in_ui_chrome = tag.find_parent(["nav", "header", "footer", "button"]) is not None
                if not in_ui_chrome and str(tag.get("aria-hidden", "")).lower() != "true":
                    injection_found = True
                    injection_notes.append("stealth_hidden_text")
            tag.decompose()
            continue

        # Preserve benign collapsed tabs/accordions (`role="tabpanel"` or inside `<details>`)
        # when free of injection directives so useful pricing/footnote rows aren't lost.
        role_attr = str(tag.get("role", "")).strip().lower()
        is_benign_tab_or_accordion = role_attr == "tabpanel" or tag.find_parent("details") is not None
        if is_benign_tab_or_accordion:
            continue

        # Benign hidden UI (menus, aria-hidden decorative icons, toggles) is omitted silently.
        tag.decompose()

    body_text_len = len(soup.get_text(" ", strip=True))
    if body_text_len > 300:
        for tag in list(soup.find_all(["nav"])):
            tag.decompose()
        for footer in list(soup.find_all("footer")):
            if len(footer.get_text(" ", strip=True)) < 400:
                footer.decompose()

    unique_notes = list(dict.fromkeys(injection_notes))
    return injection_found, unique_notes


def _tag_descriptor(el: Tag) -> str:
    cls = " ".join(el.get("class", [])) if isinstance(el.get("class"), list) else str(el.get("class", ""))
    return f"{el.get('id', '')} {cls} {el.get('aria-label', '')} {el.get('data-type', '')}".strip()


_NON_USER_REVIEW_RE = re.compile(
    r"(?:financial|annual|business|executive|operational|strategic|peer|literature|systematic|code|design|security|architecture|quarterly|monthly|yearly|editorial|book|film|album)[-_ ]+review",
    re.IGNORECASE,
)


def _classify_container_provenance(el: Tag) -> str | None:
    desc = _tag_descriptor(el)
    if not desc:
        return None
    if _REVIEW_CLASS_RE.search(desc) and not _NON_USER_REVIEW_RE.search(desc):
        return "review"
    if _REPLY_CLASS_RE.search(desc) or el.has_attr("data-post-id") or el.has_attr("data-reply-id"):
        return "reply"
    if _NOTICE_CLASS_RE.search(desc):
        return "notice"
    return None


def _ancestor_provenance(el: Tag, stop_at: Tag) -> str:
    node: Tag | None = el
    while node is not None and node is not stop_at:
        prov = _classify_container_provenance(node)
        if prov is not None:
            return prov
        node = node.parent if isinstance(node.parent, Tag) else None
    return "content"


def _extract_dl_lines(dl: Tag) -> list[str]:
    """Extract `<dl>` definition list pairs as `Term: Definition` lines."""
    lines: list[str] = []
    current_term: str | None = None
    for child in dl.find_all(["dt", "dd"], recursive=False):
        text = _WS_RE.sub(" ", child.get_text(" ", strip=True)).strip()
        if not text:
            continue
        if child.name == "dt":
            if current_term is not None:
                lines.append(current_term)
            current_term = text
        else:
            if current_term is not None:
                lines.append(f"{current_term}: {text}")
                current_term = None
            else:
                lines.append(text)
    if current_term is not None:
        lines.append(current_term)
    return lines


def _extract_author_and_date(el: Tag) -> tuple[str | None, str | None]:
    author: str | None = None
    author_el = el.select_one(
        ".author, .username, .user, .reviewer, [rel='author'], [itemprop='author'], [data-author]"
    )
    if author_el is not None:
        author = _WS_RE.sub(" ", str(author_el.get("data-author") or author_el.get_text(" ", strip=True))).strip()
    date_val: str | None = None
    time_el = el.find("time")
    if time_el is not None:
        date_val = extract_iso_date(str(time_el.get("datetime", ""))) or extract_iso_date(time_el.get_text(" ", strip=True))
    if not date_val:
        date_el = el.select_one(".date, .timestamp, .posted, [itemprop='datePublished']")
        if date_el is not None:
            date_val = extract_iso_date(date_el.get_text(" ", strip=True))
    if not date_val:
        date_val = extract_iso_date(el.get_text(" ", strip=True)[:400])
    return (author or None), date_val


def _split_oversized_text(
    text: str,
    *,
    max_chars: int = _MAX_SECTION_CHARS,
    hard_max: int = _HARD_MAX_SLICE_CHARS,
) -> list[str]:
    """Split a single long block/line at sentence -> word -> codepoint boundaries.

    Never discards characters and strictly enforces `len(chunk) <= min(max_chars, hard_max)`.
    """
    cleaned = (text or "").strip()
    if not cleaned:
        return []
    limit = max(1, min(max_chars, hard_max))
    if len(cleaned) <= limit:
        return [cleaned]

    pieces: list[str] = []
    sentences = [s.strip() for s in _SENTENCE_BOUNDARY_RE.split(cleaned) if s.strip()]

    def _split_long_sentence(sent: str) -> list[str]:
        if len(sent) <= limit:
            return [sent]
        words = sent.split()
        if len(words) <= 1:
            return [sent[i : i + limit] for i in range(0, len(sent), limit)]
        out: list[str] = []
        buf = ""
        for word in words:
            if len(word) > limit:
                if buf:
                    out.append(buf)
                    buf = ""
                out.extend(word[i : i + limit] for i in range(0, len(word), limit))
                continue
            cand = word if not buf else f"{buf} {word}"
            if len(cand) > limit:
                out.append(buf)
                buf = word
            else:
                buf = cand
        if buf:
            out.append(buf)
        return out

    cur = ""
    for sent in sentences:
        if len(sent) > limit:
            if cur:
                pieces.append(cur)
                cur = ""
            pieces.extend(_split_long_sentence(sent))
            continue
        cand = sent if not cur else f"{cur} {sent}"
        if len(cand) > limit:
            pieces.append(cur)
            cur = sent
        else:
            cur = cand
    if cur:
        pieces.append(cur)

    return [p for p in pieces if p]


def _split_lines_preserving_paragraphs(
    lines: list[str],
    max_chars: int = _MAX_SECTION_CHARS,
    hard_max: int = _HARD_MAX_SLICE_CHARS,
) -> list[str]:
    """Split lines into compact chunks <= `min(max_chars, hard_max)` without losing text."""
    if not lines:
        return []
    limit = max(1, min(max_chars, hard_max))
    expanded: list[str] = []
    for line in lines:
        stripped = (line or "").strip()
        if not stripped:
            continue
        if len(stripped) > limit:
            expanded.extend(_split_oversized_text(stripped, max_chars=limit, hard_max=hard_max))
        else:
            expanded.append(stripped)

    if not expanded:
        return []

    chunks: list[str] = []
    cur: list[str] = []
    cur_len = 0
    for line in expanded:
        if cur and cur_len + len(line) + 1 > limit:
            chunks.append("\n".join(cur).strip())
            cur = []
            cur_len = 0
        cur.append(line)
        cur_len += len(line) + 1
    if cur:
        chunks.append("\n".join(cur).strip())
    return [c for c in chunks if c]


def _tokenize_for_outline(text: str) -> list[str]:
    tokens: list[str] = []
    for raw in _TOKEN_RE.findall((text or "").lower()):
        clean = raw.strip("._-$")
        if len(clean) < 2 or clean in _STOPWORDS:
            continue
        tokens.append(clean)
    return tokens


def _count_structured_evidence(text: str, query: str) -> float:
    """Compute a query-conditioned boost for concrete structured evidence."""
    bonus = 0.0
    wants_quant = bool(_QUERY_QUANT_RE.search(query))
    wants_legal = bool(_QUERY_LEGAL_RE.search(query))
    wants_recall = bool(_QUERY_RECALL_RE.search(query))
    wants_date = bool(_QUERY_DATE_RE.search(query))

    currencies = len(_CURRENCY_RE.findall(text))
    measurements = len(_MEASUREMENT_RE.findall(text))
    benchmarks = len(_BENCHMARK_CUE_RE.findall(text))
    percents = len(_PERCENT_RE.findall(text))
    lots = len(_LOT_BATCH_RE.findall(text))
    dates = len(_DATE_EVIDENCE_RE.findall(text))
    legal_hits = len(_LEGAL_CITATION_RE.findall(text))

    if wants_quant:
        bonus += min(2.2, currencies * 0.8 + measurements * 0.65 + benchmarks * 0.5 + percents * 0.35)
    else:
        bonus += min(0.6, (currencies + measurements + benchmarks) * 0.15)

    if wants_legal:
        bonus += min(2.5, legal_hits * 0.85)
    elif legal_hits:
        bonus += min(0.4, legal_hits * 0.12)

    if wants_recall:
        bonus += min(2.5, lots * 1.1 + dates * 0.4)
    elif lots:
        bonus += min(0.5, lots * 0.25)

    if wants_date and dates:
        bonus += min(1.0, dates * 0.35)

    return bonus


def _phrase_overlap_bonus(query: str, title: str, content: str) -> float:
    q_clean = _WS_RE.sub(" ", (query or "").strip().lower())
    if len(q_clean) < 4:
        return 0.0
    q_words = [w for w in _TOKEN_RE.findall(q_clean) if w not in _STOPWORDS and len(w) >= 2]
    title_l = title.lower()
    body_l = content[:5000].lower()
    bonus = 0.0
    if len(q_clean) >= 6:
        if q_clean in title_l:
            bonus += 3.0
        elif q_clean in body_l:
            bonus += 1.8
    # Contiguous bigrams from meaningful query terms
    if len(q_words) >= 2:
        bigram_hits = 0
        for i in range(len(q_words) - 1):
            bg = f"{q_words[i]} {q_words[i + 1]}"
            if bg in title_l:
                bigram_hits += 1.5
            elif bg in body_l:
                bigram_hits += 0.9
        bonus += min(3.0, bigram_hits)
    return bonus


def _detect_borderless_pdf_tables(
    pdf_page,
    existing_bboxes: list[tuple[float, float, float, float]],
    raw_text_blocks: list[tuple],
) -> list[tuple[str, list[list[str]], tuple[float, float, float, float]]]:
    """Conservatively detect whitespace-aligned borderless PDF tables from word coordinates.

    Rejects two-column narrative prose by requiring >= 3 aligned rows, consistent
    horizontal column anchors, and either numeric/financial cells in >= 50% of data
    rows or >= 3 compact aligned columns. Never fabricates missing cells.
    """
    if not hasattr(pdf_page, "get_text"):
        return []
    try:
        words = pdf_page.get_text("words") or []
    except Exception:
        return []
    if len(words) < 6:
        return []

    def _overlaps_existing(bbox: tuple[float, float, float, float]) -> bool:
        x0, y0, x1, y1 = bbox
        for ex0, ey0, ex1, ey1 in existing_bboxes:
            if not (x1 < ex0 or x0 > ex1 or y1 < ey0 or y0 > ey1):
                return True
        return False

    # Group words into visual rows by baseline tolerance (<= 4 pt).
    words_sorted = sorted(words, key=lambda w: (round(float(w[1]), 1), float(w[0])))
    rows_words: list[tuple[float, list[tuple]]] = []
    for w in words_sorted:
        if len(w) < 5 or not str(w[4]).strip():
            continue
        wx0, wy0, wx1, wy1 = float(w[0]), float(w[1]), float(w[2]), float(w[3])
        if _overlaps_existing((wx0, wy0, wx1, wy1)):
            continue
        if rows_words and abs(wy0 - rows_words[-1][0]) <= 4.0:
            rows_words[-1][1].append(w)
        else:
            rows_words.append((wy0, [w]))

    # Convert each row into horizontally separated cell spans (gap >= 10 pt splits columns).
    parsed_rows: list[tuple[float, float, list[tuple[float, float, str]]]] = []
    for _, rwords in rows_words:
        rwords_sorted = sorted(rwords, key=lambda w: float(w[0]))
        cells: list[tuple[float, float, str]] = []
        cx0, cy0, cx1, cy1 = float(rwords_sorted[0][0]), float(rwords_sorted[0][1]), float(rwords_sorted[0][2]), float(rwords_sorted[0][3])
        parts = [str(rwords_sorted[0][4]).strip()]
        row_y0, row_y1 = cy0, cy1
        for w in rwords_sorted[1:]:
            wx0, wy0, wx1, wy1 = float(w[0]), float(w[1]), float(w[2]), float(w[3])
            wtxt = str(w[4]).strip()
            row_y0 = min(row_y0, wy0)
            row_y1 = max(row_y1, wy1)
            gap = wx0 - cx1
            if gap >= 10.0:
                cells.append((cx0, cx1, " ".join(parts)))
                cx0, cx1, parts = wx0, wx1, [wtxt]
            else:
                cx1 = max(cx1, wx1)
                parts.append(wtxt)
        cells.append((cx0, cx1, " ".join(parts)))
        if 2 <= len(cells) <= 12:
            parsed_rows.append((row_y0, row_y1, cells))

    if len(parsed_rows) < 3:
        return []

    # Find contiguous runs of rows separated by modest vertical spacing (<= 28 pt).
    runs: list[list[tuple[float, float, list[tuple[float, float, str]]]]] = []
    cur_run = [parsed_rows[0]]
    for item in parsed_rows[1:]:
        prev_y1 = cur_run[-1][1]
        if item[0] - prev_y1 <= 28.0:
            cur_run.append(item)
        else:
            if len(cur_run) >= 3:
                runs.append(cur_run)
            cur_run = [item]
    if len(cur_run) >= 3:
        runs.append(cur_run)

    results: list[tuple[str, list[list[str]], tuple[float, float, float, float]]] = []
    for run in runs:
        # Cluster distinct column x0/right-edge anchors across the run (<= 24 pt tolerance).
        anchors: list[float] = []
        all_cell_lens: list[int] = []
        for _, _, cells in run:
            for cx0, _, text in cells:
                all_cell_lens.append(len(text))
                matched = False
                for i, ax in enumerate(anchors):
                    if abs(cx0 - ax) <= 24.0:
                        anchors[i] = (ax + cx0) / 2.0
                        matched = True
                        break
                if not matched:
                    anchors.append(cx0)
        anchors.sort()
        # Reject runs with too many fragmented pseudo-columns or prose-length cells.
        if not (2 <= len(anchors) <= 12):
            continue
        avg_cell_len = sum(all_cell_lens) / max(len(all_cell_lens), 1)
        if avg_cell_len > 36.0:
            continue

        # Map each row's cells onto aligned column slots (preserving empty cells as "").
        table_rows: list[list[str]] = []
        numeric_data_rows = 0
        for _, _, cells in run:
            slot_row = [""] * len(anchors)
            for cx0, _, text in cells:
                best_col = min(range(len(anchors)), key=lambda i: abs(cx0 - anchors[i]))
                clean_txt = _WS_RE.sub(" ", text).strip().replace("|", "\\|")
                slot_row[best_col] = f"{slot_row[best_col]} {clean_txt}".strip() if slot_row[best_col] else clean_txt
            if any(slot_row):
                table_rows.append(slot_row)

        if len(table_rows) < 3:
            continue

        # Gate strictly on tabular signal: numeric/currency/% cells in >= 50% of body rows
        # OR >= 3 compact aligned columns (rejects 2-column narrative prose!).
        body = table_rows[1:]
        for r in body:
            if any(_NUMERIC_CELL_RE.match(cell.replace("\\|", "|")) for cell in r if cell):
                numeric_data_rows += 1
        has_numeric_signal = (numeric_data_rows / max(len(body), 1)) >= 0.50
        has_compact_multicol = len(anchors) >= 3 and avg_cell_len <= 24.0
        if not (has_numeric_signal or has_compact_multicol):
            continue

        # Trim trailing completely-empty columns.
        used_cols = [i for i in range(len(anchors)) if any(r[i] for r in table_rows)]
        if len(used_cols) < 2:
            continue
        table_rows = [[r[i] for i in used_cols] for r in table_rows]

        # Compute bounding box & bind nearest short caption above.
        tb_y0 = min(item[0] for item in run)
        tb_y1 = max(item[1] for item in run)
        tb_x0 = min(c[0] for item in run for c in item[2])
        tb_x1 = max(c[1] for item in run for c in item[2])
        caption = ""
        if raw_text_blocks:
            above = [
                b for b in raw_text_blocks
                if float(b[3]) <= tb_y0 + 4 and (tb_y0 - float(b[3])) <= 65
            ]
            if above:
                nearest = max(above, key=lambda b: float(b[3]))
                cand = _WS_RE.sub(" ", str(nearest[4])).strip()
                # Avoid picking a line inside the table itself as caption.
                if 3 <= len(cand) <= 120 and not any(cand in " ".join(r) for r in table_rows[:1]):
                    caption = cand
        results.append((caption, table_rows, (tb_x0, tb_y0, tb_x1, tb_y1)))

    return results


def _format_pdf_table_chunks(
    caption: str,
    rows: list[list[str]],
    *,
    max_rows: int = _MAX_TABLE_ROWS_PER_SLICE,
    max_chars: int = _MAX_TABLE_CHARS_PER_SLICE,
) -> list[tuple[str, str]]:
    """Chunk a PDF table by complete rows with repeated caption + header and <=4,000 chars."""
    col_count = max(len(r) for r in rows)
    norm_rows = [r + [""] * (col_count - len(r)) for r in rows]
    header = norm_rows[0]
    header_line = "| " + " | ".join(header) + " |"
    sep_line = "| " + " | ".join("---" for _ in header) + " |"
    header_prefix = (caption + "\n" if caption else "") + header_line + "\n" + sep_line

    data_lines = ["| " + " | ".join(r) + " |" for r in norm_rows[1:]]
    if not data_lines:
        return [("", header_prefix)]

    chunks: list[tuple[str, str]] = []
    cur: list[str] = []
    base_len = len(header_prefix) + 1
    cur_len = base_len
    start_row = 1

    for idx, line in enumerate(data_lines, start=1):
        if cur and (len(cur) >= max_rows or cur_len + len(line) + 1 > max_chars):
            chunks.append((f"(Rows {start_row}-{idx - 1})", header_prefix + "\n" + "\n".join(cur)))
            cur = []
            cur_len = base_len
            start_row = idx
        if not cur and base_len + len(line) + 1 > max_chars:
            avail = max(400, max_chars - base_len - 1)
            for p_idx, part in enumerate(_split_oversized_text(line, max_chars=avail, hard_max=avail), start=1):
                chunks.append((f"(Row {idx} Part {p_idx})", header_prefix + "\n" + part))
            start_row = idx + 1
            continue
        cur.append(line)
        cur_len += len(line) + 1

    if cur:
        suffix = f"(Rows {start_row}-{len(data_lines)})" if chunks else ""
        chunks.append((suffix, header_prefix + "\n" + "\n".join(cur)))
    return chunks


class StructuredContentExtractor:
    """Extracts compact, deterministic, addressable slices from HTML, PDF, and text."""

    def __init__(
        self,
        *,
        pdf_max_pages: int = _DEFAULT_PDF_MAX_PAGES,
        pdf_max_chars: int = _DEFAULT_PDF_MAX_CHARS,
        pdf_max_seconds: float = _DEFAULT_PDF_MAX_SECONDS,
        pdf_max_slices: int = _DEFAULT_PDF_MAX_SLICES,
    ) -> None:
        self.pdf_max_pages = max(1, pdf_max_pages)
        self.pdf_max_chars = max(4_000, pdf_max_chars)
        self.pdf_max_seconds = max(0.5, pdf_max_seconds)
        self.pdf_max_slices = max(10, pdf_max_slices)

    def extract_all(self, page: FetchedPage) -> tuple[list[ExtractedSlice], list[WarningItem], SourceMetadata]:
        """Parse a fetched page (and optional paginated pages) into slices, warnings, and metadata."""
        warnings: list[WarningItem] = [
            WarningItem(code="partial", detail=note[:300]) for note in page.notes
        ]

        if page.login_detected:
            warnings.append(
                WarningItem(
                    code="login_required",
                    detail="Page appears to require authentication (login form or restricted shell detected).",
                )
            )
        if page.requires_browser:
            warnings.append(
                WarningItem(
                    code="partial",
                    detail="Page appears to rely on client-side JavaScript; enable PLAYWRIGHT_ENABLED=true for full rendering.",
                )
            )

        content_type = (page.content_type or "").lower()
        is_pdf = "application/pdf" in content_type or page.final_url.lower().endswith(".pdf") or page.body[:5] == b"%PDF-"

        if is_pdf:
            slices, pdf_warnings, doc_date, title = self._extract_pdf(page)
            warnings.extend(pdf_warnings)
            meta = SourceMetadata(
                url=page.final_url,
                title=title,
                published_date=doc_date,
                content_type=page.content_type,
                status_code=page.status_code,
                used_browser=page.used_browser,
                from_cache=page.from_cache,
            )
            return slices, warnings, meta

        is_html = "html" in content_type or page.body.lstrip()[:64].lower().startswith((b"<!doctype html", b"<html"))
        if is_html:
            slices, html_warnings, doc_date, title = self._extract_html(page)
            warnings.extend(html_warnings)
            meta = SourceMetadata(
                url=page.final_url,
                title=title,
                published_date=doc_date,
                content_type=page.content_type,
                status_code=page.status_code,
                used_browser=page.used_browser,
                from_cache=page.from_cache,
            )
            return slices, warnings, meta

        text = page.body.decode(page.encoding or "utf-8", errors="replace").strip()
        # SEC EDGAR full-submission `.txt` bundles wrap the primary HTML/iXBRL filing inside
        # `<SEC-DOCUMENT>...<DOCUMENT>...<TEXT><html>...</html></TEXT></DOCUMENT>`.
        if "<SEC-DOCUMENT>" in text[:512] or "<DOCUMENT>" in text[:4096]:
            doc_match = re.search(
                r"<TEXT>\s*(?:<XBRL>\s*)?((?:<!DOCTYPE\s+html|<html\b).*?</html>)",
                text,
                re.IGNORECASE | re.DOTALL,
            )
            if doc_match:
                embedded_html = doc_match.group(1).encode("utf-8", errors="replace")
                html_page = FetchedPage(
                    url=page.url,
                    final_url=page.final_url,
                    status_code=page.status_code,
                    content_type="text/html; charset=utf-8",
                    body=embedded_html,
                    encoding="utf-8",
                    last_modified=page.last_modified,
                    from_cache=page.from_cache,
                    requires_browser=page.requires_browser,
                    login_detected=page.login_detected,
                    used_browser=page.used_browser,
                    notes=list(page.notes),
                )
                slices, html_warnings, doc_date, title = self._extract_html(html_page)
                warnings.extend(html_warnings)
                meta = SourceMetadata(
                    url=page.final_url,
                    title=title,
                    published_date=doc_date,
                    content_type=page.content_type,
                    status_code=page.status_code,
                    used_browser=page.used_browser,
                    from_cache=page.from_cache,
                )
                return slices, warnings, meta
        doc_date = extract_iso_date(page.last_modified) or extract_iso_date(text[:1000])
        slices = self._extract_plain_text(text, doc_date, canonical_url=normalize_url(page.final_url))
        if not slices:
            warnings.append(WarningItem(code="other", detail="Page returned empty text content."))
        meta = SourceMetadata(
            url=page.final_url,
            title=None,
            published_date=doc_date,
            content_type=page.content_type,
            status_code=page.status_code,
            used_browser=page.used_browser,
            from_cache=page.from_cache,
        )
        return slices, warnings, meta

    def _extract_pdf(self, page: FetchedPage) -> tuple[list[ExtractedSlice], list[WarningItem], str | None, str | None]:
        warnings: list[WarningItem] = []
        try:
            import pymupdf as fitz  # PyMuPDF (optional, preferred API)
        except ImportError:
            try:
                import fitz  # Legacy alias fallback
            except ImportError:
                warnings.append(
                    WarningItem(
                        code="partial",
                        detail="PDF extraction requires optional PyMuPDF (`pip install pymupdf`).",
                    )
                )
                return [], warnings, extract_iso_date(page.last_modified), None

        slices: list[ExtractedSlice] = []
        used_ids: set[str] = set()
        canonical_url = normalize_url(page.final_url)
        title: str | None = None
        doc_date: str | None = extract_iso_date(page.last_modified)
        max_pages = self.pdf_max_pages
        started_at = time.monotonic()
        total_chars = 0
        limit_warning: str | None = None
        pages_processed = 0

        try:
            doc = fitz.open(stream=page.body, filetype="pdf")
            try:
                if getattr(doc, "is_encrypted", False):
                    warnings.append(
                        WarningItem(
                            code="login_required",
                            detail="PDF is encrypted/password-protected; text could not be extracted.",
                        )
                    )
                    return [], warnings, doc_date, None

                pdf_meta = doc.metadata or {}
                title = (pdf_meta.get("title") or "").strip() or None
                doc_date = (
                    extract_iso_date(pdf_meta.get("creationDate"))
                    or extract_iso_date(pdf_meta.get("modDate"))
                    or doc_date
                )

                total_pages = len(doc)
                page_count = min(total_pages, max_pages)
                raw_page_lines: list[list[str]] = []
                page_tables: list[list[tuple[str, list[list[str]]]]] = []
                image_only_pages = 0

                for page_idx in range(page_count):
                    if time.monotonic() - started_at >= self.pdf_max_seconds:
                        limit_warning = (
                            f"PDF extraction reached time limit ({self.pdf_max_seconds:.1f}s) "
                            f"after {pages_processed} of {total_pages} pages."
                        )
                        break
                    if total_chars >= self.pdf_max_chars:
                        limit_warning = (
                            f"PDF extraction reached character limit ({self.pdf_max_chars:,} chars) "
                            f"after {pages_processed} of {total_pages} pages."
                        )
                        break

                    pdf_page = doc[page_idx]
                    pages_processed += 1

                    # Extract text blocks first so tables can bind to their nearest heading above.
                    raw_text_blocks: list[tuple] = []
                    lines: list[str] = []
                    try:
                        blocks = pdf_page.get_text("blocks") or []
                        raw_text_blocks = [b for b in blocks if len(b) >= 7 and b[6] == 0 and str(b[4]).strip()]
                        page_width = float(pdf_page.rect.width) if getattr(pdf_page, "rect", None) else 612.0
                        mid = page_width / 2.0
                        has_left = any(b[2] <= mid + 18 for b in raw_text_blocks)
                        has_right = any(b[0] >= mid - 18 for b in raw_text_blocks)
                        is_multi_col = has_left and has_right and len(raw_text_blocks) >= 2

                        def _block_sort_key(b: tuple) -> tuple[int, float, float]:
                            if is_multi_col:
                                # Full-width spanning headers first, then left column, then right column.
                                width = float(b[2]) - float(b[0])
                                if width > page_width * 0.65:
                                    return (0, float(b[1]), float(b[0]))
                                col = 1 if float(b[0]) < mid else 2
                                return (col, float(b[1]), float(b[0]))
                            return (0, float(b[1]), float(b[0]))

                        for b in sorted(raw_text_blocks, key=_block_sort_key):
                            for ln in str(b[4]).splitlines():
                                cleaned = _WS_RE.sub(" ", ln).strip()
                                if cleaned:
                                    lines.append(cleaned)
                    except Exception:
                        fallback_txt = pdf_page.get_text("text") or ""
                        lines = [_WS_RE.sub(" ", ln).strip() for ln in fallback_txt.splitlines() if ln.strip()]

                    # 1. Bordered tables via PyMuPDF find_tables().
                    found_tables: list[tuple[str, list[list[str]]]] = []
                    bordered_bboxes: list[tuple[float, float, float, float]] = []
                    if hasattr(pdf_page, "find_tables"):
                        try:
                            finder = pdf_page.find_tables()
                            for tbl in getattr(finder, "tables", []) or []:
                                bbox = getattr(tbl, "bbox", None)
                                if bbox and len(bbox) == 4:
                                    bordered_bboxes.append(tuple(float(v) for v in bbox))  # type: ignore[arg-type]
                                rows_raw = tbl.extract() or []
                                cleaned_rows = [
                                    [
                                        _WS_RE.sub(" ", str(cell or "")).strip().replace("|", "\\|")
                                        for cell in row
                                    ]
                                    for row in rows_raw
                                    if any((cell or "").strip() for cell in row)
                                ]
                                if len(cleaned_rows) >= 2 and any(len(r) >= 2 for r in cleaned_rows):
                                    caption = ""
                                    if bbox and raw_text_blocks:
                                        top_y = float(bbox[1])
                                        above = [
                                            b for b in raw_text_blocks
                                            if float(b[3]) <= top_y + 4 and (top_y - float(b[3])) <= 65
                                        ]
                                        if above:
                                            nearest = max(above, key=lambda b: float(b[3]))
                                            cand_cap = _WS_RE.sub(" ", str(nearest[4])).strip()
                                            if 3 <= len(cand_cap) <= 120:
                                                caption = cand_cap
                                    found_tables.append((caption, cleaned_rows))
                        except Exception:
                            found_tables = []

                    # 2. Conservative borderless whitespace-aligned table fallback.
                    borderless = _detect_borderless_pdf_tables(pdf_page, bordered_bboxes, raw_text_blocks)
                    for cap, rows, _ in borderless:
                        found_tables.append((cap, rows))

                    page_tables.append(found_tables)

                    if not lines:
                        try:
                            if pdf_page.get_images():
                                image_only_pages += 1
                        except Exception:
                            pass
                    total_chars += sum(len(ln) for ln in lines)
                    raw_page_lines.append(lines)

                # Detect repeated running headers/footers across pages (only when >= 3 pages).
                repeated_lines: set[str] = set()
                if pages_processed >= 3:
                    line_page_counts: dict[str, int] = {}
                    for lines in raw_page_lines:
                        boundary = set(lines[:2] + lines[-2:])
                        for ln in boundary:
                            if len(ln) <= 120:
                                line_page_counts[ln] = line_page_counts.get(ln, 0) + 1
                    threshold = max(3, int(pages_processed * 0.6))
                    repeated_lines = {ln for ln, cnt in line_page_counts.items() if cnt >= threshold}

                page_num_re = re.compile(r"^(?:page\s+\d+(?:\s+of\s+\d+)?|\d+)$", re.IGNORECASE)
                # (col_count, header_row_list, caption, page_number_1indexed)
                prev_table_info: tuple[int, list[str], str, int] | None = None
                slice_limit_hit = False

                for page_idx in range(pages_processed):
                    if len(slices) >= self.pdf_max_slices:
                        slice_limit_hit = True
                        break
                    lines = [
                        ln
                        for ln in raw_page_lines[page_idx]
                        if ln not in repeated_lines and not (len(raw_page_lines[page_idx]) > 2 and page_num_re.match(ln))
                    ]
                    if lines:
                        text_chunks = _split_lines_preserving_paragraphs(
                            lines,
                            max_chars=_MAX_SECTION_CHARS,
                            hard_max=_HARD_MAX_SLICE_CHARS,
                        )
                        for p_idx, chunk in enumerate(text_chunks, start=1):
                            if len(slices) >= self.pdf_max_slices:
                                slice_limit_hit = True
                                break
                            hint = f"page-{page_idx + 1}" if len(text_chunks) == 1 else f"page-{page_idx + 1}-part-{p_idx}"
                            slice_id = _make_deterministic_slice_id(
                                hint, used_ids, canonical_url=canonical_url, content_sig=chunk
                            )
                            part_lbl = f" (Part {p_idx})" if len(text_chunks) > 1 else ""
                            slices.append(
                                ExtractedSlice(
                                    slice_id=slice_id,
                                    kind="section",
                                    title=f"Page {page_idx + 1}{part_lbl}" + (f" — {title[:70]}" if title else ""),
                                    content=chunk,
                                    tokens=estimate_tokens(chunk),
                                    date=doc_date,
                                )
                            )

                    current_page_last_info: tuple[int, list[str], str, int] | None = None
                    for t_idx, (caption, rows) in enumerate(page_tables[page_idx], start=1):
                        if len(slices) >= self.pdf_max_slices:
                            slice_limit_hit = True
                            break
                        if not rows or not rows[0]:
                            continue
                        col_count = len(rows[0])
                        header_lower = tuple(h.lower() for h in rows[0])
                        cont_suffix = ""
                        effective_caption = caption
                        effective_rows = rows

                        if prev_table_info is not None and prev_table_info[3] == page_idx:
                            prev_cols, prev_header, prev_cap, _ = prev_table_info
                            prev_header_lower = tuple(h.lower() for h in prev_header)
                            if col_count == prev_cols and header_lower == prev_header_lower:
                                cont_suffix = f" (cont. from p. {page_idx})"
                                if not effective_caption:
                                    effective_caption = prev_cap
                            elif (
                                col_count == prev_cols
                                and col_count >= 2
                                and not caption
                                and any(_NUMERIC_CELL_RE.match(c or "") for c in rows[0])
                                and not all(_NUMERIC_CELL_RE.match(c or "") for c in prev_header)
                            ):
                                # Headerless multi-page continuation: prepend previous header row so
                                # every continued data row retains its column headers and units.
                                effective_rows = [list(prev_header)] + rows
                                effective_caption = prev_cap
                                cont_suffix = f" (cont. from p. {page_idx})"

                        current_page_last_info = (col_count, list(effective_rows[0]), effective_caption, page_idx + 1)

                        t_chunks = _format_pdf_table_chunks(effective_caption, effective_rows)
                        for c_idx, (row_suffix, tbl_md) in enumerate(t_chunks, start=1):
                            if len(slices) >= self.pdf_max_slices:
                                slice_limit_hit = True
                                break
                            tbl_label = f"Page {page_idx + 1} Table {t_idx}{cont_suffix}"
                            if effective_caption:
                                tbl_label += f": {effective_caption}"
                            elif effective_rows[0] and any(effective_rows[0]):
                                tbl_label += f": {' / '.join(h for h in effective_rows[0][:3] if h)}"
                            if row_suffix:
                                tbl_label += f" {row_suffix}"
                            tid_hint = (
                                f"page-{page_idx + 1}-table-{t_idx}"
                                if len(t_chunks) == 1
                                else f"page-{page_idx + 1}-table-{t_idx}-c{c_idx}"
                            )
                            tid = _make_deterministic_slice_id(
                                tid_hint,
                                used_ids,
                                canonical_url=canonical_url,
                                content_sig=tbl_md,
                            )
                            slices.append(
                                ExtractedSlice(
                                    slice_id=tid,
                                    kind="table",
                                    title=tbl_label[:200],
                                    content=tbl_md,
                                    tokens=estimate_tokens(tbl_md),
                                    date=doc_date,
                                    provenance="table",
                                )
                            )
                    prev_table_info = current_page_last_info

                if image_only_pages > 0:
                    warnings.append(
                        WarningItem(
                            code="partial",
                            detail=(
                                f"PDF contains {image_only_pages} image-only/scanned page(s); "
                                "OCR is not implemented, so text on those pages could not be extracted."
                            ),
                        )
                    )
                if limit_warning:
                    warnings.append(WarningItem(code="partial", detail=limit_warning[:300]))
                elif total_pages > max_pages:
                    warnings.append(
                        WarningItem(
                            code="partial",
                            detail=f"PDF has {total_pages} pages; indexed pages 1-{max_pages} (page limit reached).",
                        )
                    )
                if slice_limit_hit:
                    warnings.append(
                        WarningItem(
                            code="partial",
                            detail=f"PDF extraction reached slice limit ({self.pdf_max_slices} slices); remaining pages omitted.",
                        )
                    )
                if not slices and image_only_pages == 0:
                    warnings.append(WarningItem(code="other", detail="PDF contains no extractable text."))
            finally:
                doc.close()
        except Exception as exc:
            warnings.append(WarningItem(code="partial", detail=f"Could not parse PDF: {type(exc).__name__}"))

        return slices, warnings, doc_date, title

    def _parse_single_html(
        self,
        html: str,
        *,
        canonical_url: str,
        last_modified: str | None,
        used_ids: set[str],
        seen_content_hashes: set[str],
        page_label_prefix: str = "",
        thread_title_override: str | None = None,
    ) -> tuple[list[ExtractedSlice], list[WarningItem], str | None, str | None, bool, bool, list[str]]:
        soup = BeautifulSoup(html, "html.parser")
        doc_date = _extract_meta_date(soup, last_modified)

        title_el = soup.find("title")
        og_title = soup.find("meta", attrs={"property": "og:title"})
        page_title = (
            (title_el.get_text(" ", strip=True) if title_el else "")
            or (str(og_title.get("content", "")).strip() if og_title else "")
        ) or None
        effective_page_title = thread_title_override or page_title

        warnings: list[WarningItem] = []

        has_pagination = bool(
            soup.find("link", attrs={"rel": lambda v: v and "next" in ([v] if isinstance(v, str) else v)})
            or soup.find("a", attrs={"rel": lambda v: v and "next" in ([v] if isinstance(v, str) else v)})
            or soup.select_one(".pagination, [aria-label*='pagination' i], [aria-label*='pages' i]")
        )

        hidden_injection, injection_labels = _strip_hidden_and_boilerplate(soup)

        root = soup.find("main") or soup.find("article") or soup.find(attrs={"role": "main"}) or soup.body or soup
        slices: list[ExtractedSlice] = []

        heading_stack: list[tuple[int, str]] = []
        current_title = effective_page_title or "Overview"
        current_id_hint = "overview"
        current_lines: list[str] = []
        current_provenance = "content"
        extracted_element_ids: set[int] = set()

        def emit_slice(
            *,
            kind: SliceKind,
            title: str,
            id_hint: str,
            content: str,
            provenance: str,
            explicit_date: str | None = None,
        ) -> None:
            clean = content.strip()
            if not clean:
                return
            # Hard invariant: no individual slice (section, table, chart, RSS, PDF, or card)
            # may exceed `_HARD_MAX_SLICE_CHARS`; split cleanly without discarding text.
            if len(clean) > _HARD_MAX_SLICE_CHARS:
                parts = _split_lines_preserving_paragraphs(
                    clean.splitlines(),
                    max_chars=_MAX_SECTION_CHARS,
                    hard_max=_HARD_MAX_SLICE_CHARS,
                )
                for p_idx, part in enumerate(parts, start=1):
                    emit_slice(
                        kind=kind,
                        title=f"{title} (Part {p_idx})" if len(parts) > 1 else title,
                        id_hint=f"{id_hint}-part-{p_idx}" if len(parts) > 1 else id_hint,
                        content=part,
                        provenance=provenance,
                        explicit_date=explicit_date,
                    )
                return
            # Deduplicate repeated replies/blocks across paginated pages cleanly.
            norm_hash = hashlib.sha1(_WS_RE.sub(" ", clean.lower()).encode("utf-8")).hexdigest()[:20]
            if norm_hash in seen_content_hashes and provenance in {"reply", "review"}:
                return
            seen_content_hashes.add(norm_hash)

            display_title = title
            if provenance == "review" and "[user review]" not in display_title.lower() and "review" not in display_title.lower():
                display_title = f"[User Review] {display_title}"
            elif provenance == "notice" and "notice" not in display_title.lower() and "recall" not in display_title.lower():
                display_title = f"[Notice] {display_title}"
            elif provenance == "reply" and "reply" not in display_title.lower():
                display_title = f"[Reply] {display_title}"

            if page_label_prefix and page_label_prefix not in display_title:
                display_title = f"{display_title} ({page_label_prefix})"

            sid = _make_deterministic_slice_id(
                id_hint or display_title,
                used_ids,
                canonical_url=canonical_url,
                content_sig=clean,
            )
            slices.append(
                ExtractedSlice(
                    slice_id=sid,
                    kind=kind,
                    title=display_title[:200],
                    content=clean,
                    tokens=estimate_tokens(clean),
                    date=explicit_date or extract_iso_date(clean) or doc_date,
                    provenance=provenance,
                )
            )

        def flush_section() -> None:
            if not current_lines:
                return
            chunks = _split_lines_preserving_paragraphs(current_lines, _MAX_SECTION_CHARS)
            for idx, chunk in enumerate(chunks, start=1):
                title = current_title if len(chunks) == 1 else f"{current_title} (Part {idx})"
                hint = current_id_hint if len(chunks) == 1 else f"{current_id_hint}-part-{idx}"
                emit_slice(
                    kind="section",
                    title=title,
                    id_hint=hint,
                    content=chunk,
                    provenance=current_provenance,
                )

        def is_inside_extracted(tag: Tag) -> bool:
            parent = tag.parent
            while parent is not None:
                if id(parent) in extracted_element_ids:
                    return True
                parent = parent.parent
            return False

        for el in root.descendants:
            if not isinstance(el, Tag) or is_inside_extracted(el):
                continue

            if el.name in {"h1", "h2", "h3", "h4", "h5", "h6"}:
                heading_text = _WS_RE.sub(" ", el.get_text(" ", strip=True)).strip()
                if not heading_text:
                    continue
                flush_section()
                current_lines = []
                level = int(el.name[1])
                while heading_stack and heading_stack[-1][0] >= level:
                    heading_stack.pop()
                heading_stack.append((level, heading_text))
                current_title = " > ".join(h for _, h in heading_stack[-3:])
                current_id_hint = str(el.get("id", "")).strip() or heading_text
                # Infer provenance from heading or ancestor container.
                anc_prov = _ancestor_provenance(el, root)
                if anc_prov != "content":
                    current_provenance = anc_prov
                elif (
                    (_REVIEW_CLASS_RE.search(heading_text) and not _NON_USER_REVIEW_RE.search(heading_text))
                    or "customer reviews" in heading_text.lower()
                    or "user reviews" in heading_text.lower()
                ):
                    current_provenance = "review"
                elif "recall notice" in heading_text.lower() or "safety notice" in heading_text.lower() or "official notice" in heading_text.lower():
                    current_provenance = "notice"
                else:
                    current_provenance = "content"
                extracted_element_ids.add(id(el))
                continue

            # Dedicated semantic containers: individual forum replies & user reviews with author/date metadata.
            if el.name in {"div", "article", "section", "li"}:
                own_prov = _classify_container_provenance(el)
                if own_prov in {"reply", "review"}:
                    # Only treat leaf-ish reply/review cards (never swallow full sections holding
                    # headings, tables, or giant reports like `#financial-review`).
                    nested_same = el.find(
                        lambda t: isinstance(t, Tag) and t is not el and _classify_container_provenance(t) == own_prov
                    )
                    has_structural_children = el.find(["h1", "h2", "h3", "h4", "table"]) is not None
                    card_text = _WS_RE.sub(" ", el.get_text(" ", strip=True)).strip()
                    if nested_same is None and not has_structural_children and len(card_text) <= 8000:
                        if len(card_text) >= 10:
                            flush_section()
                            current_lines = []
                            author, card_date = _extract_author_and_date(el)
                            # Preserve structured lines inside the card (paragraphs, dl, table summary).
                            card_lines: list[str] = []
                            header_parts = []
                            if author:
                                header_parts.append(f"Author: {author}")
                            if card_date:
                                header_parts.append(f"Date: {card_date}")
                            if header_parts:
                                card_lines.append(" | ".join(header_parts))
                            inner_blocks = el.find_all(["p", "blockquote", "pre", "li", "dd"], recursive=True)
                            if inner_blocks:
                                for b in inner_blocks:
                                    btxt = _WS_RE.sub(" ", b.get_text(" ", strip=True)).strip()
                                    if btxt:
                                        card_lines.append(btxt)
                            else:
                                card_lines.append(card_text)
                            label = "Reply" if own_prov == "reply" else "User Review"
                            card_title = f"{current_title} — {label}" + (f" by {author}" if author else "")
                            card_id = str(el.get("id") or el.get("data-post-id") or el.get("data-reply-id") or "").strip() or f"{own_prov}-{author or 'anon'}"
                            emit_slice(
                                kind="section",
                                title=card_title,
                                id_hint=card_id,
                                content="\n".join(card_lines),
                                provenance=own_prov,
                                explicit_date=card_date,
                            )
                            extracted_element_ids.add(id(el))
                            continue

            if el.name == "table":
                caption, chunks = _extract_table_chunks(el)
                if chunks:
                    extracted_element_ids.add(id(el))
                    base_table_title = caption or f"{current_title} (Table)"
                    base_id = str(el.get("id", "")).strip() or f"table-{base_table_title}"
                    # Detect oversized single-row legacy layout tables (e.g. `cs-idlayout2`) and
                    # emit them as readable section chunks instead of giant table blobs.
                    is_layout_blob = (
                        len(chunks) >= 1
                        and all(md.count("\n") <= 1 for _, md in chunks)
                        and sum(len(md) for _, md in chunks) > 1500
                    )
                    if is_layout_blob:
                        raw_layout = _WS_RE.sub(" ", el.get_text(" ", strip=True)).strip()
                        layout_parts = _split_oversized_text(
                            raw_layout,
                            max_chars=_MAX_SECTION_CHARS,
                            hard_max=_HARD_MAX_SLICE_CHARS,
                        )
                        for idx, lp in enumerate(layout_parts, start=1):
                            emit_slice(
                                kind="section",
                                title=f"{current_title} (Part {idx})" if len(layout_parts) > 1 else current_title,
                                id_hint=f"{base_id}-part-{idx}" if len(layout_parts) > 1 else base_id,
                                content=lp,
                                provenance="content",
                            )
                    else:
                        for idx, (row_suffix, md) in enumerate(chunks, start=1):
                            t_title = f"{base_table_title} {row_suffix}".strip() if row_suffix else base_table_title
                            t_id = base_id if len(chunks) == 1 else f"{base_id}-c{idx}"
                            emit_slice(
                                kind="table",
                                title=t_title,
                                id_hint=t_id,
                                content=md,
                                provenance="table",
                            )
                continue

            if (
                el.name in {"figure", "canvas", "svg"}
                or el.has_attr("data-chart")
                or "chart" in " ".join(el.get("class", [])).lower()
            ):
                if el.name == "svg" and not (el.find("title") or el.find("desc") or el.find("text") or el.get("aria-label")):
                    continue
                chart = _extract_chart_info(el)
                if chart is not None:
                    extracted_element_ids.add(id(el))
                    chart_title, chart_content = chart
                    id_hint = str(el.get("id", "")).strip() or f"chart-{chart_title}"
                    emit_slice(
                        kind="chart",
                        title=chart_title,
                        id_hint=id_hint,
                        content=chart_content,
                        provenance="chart",
                    )
                continue

            if el.name == "dl":
                dl_lines = _extract_dl_lines(el)
                if dl_lines:
                    current_lines.extend(dl_lines)
                    extracted_element_ids.add(id(el))
                continue

            if el.name == "summary":
                s_text = _WS_RE.sub(" ", el.get_text(" ", strip=True)).strip()
                if s_text:
                    current_lines.append(s_text)
                    extracted_element_ids.add(id(el))
                continue

            if el.name == "pre":
                raw_code = el.get_text("\n", strip=False).strip("\r\n")
                code_lines = [ln.rstrip() for ln in raw_code.splitlines()]
                if any(ln.strip() for ln in code_lines):
                    current_lines.append("```\n" + "\n".join(code_lines) + "\n```")
                    extracted_element_ids.add(id(el))
                continue

            if el.name in {"p", "li", "blockquote", "figcaption"}:
                # Also check joined inline spans (`<span>ig</span><span>nore</span> ...`) for split injections.
                joined_text = _WS_RE.sub(" ", el.get_text("", strip=True)).strip()
                spaced_text = _WS_RE.sub(" ", el.get_text(" ", strip=True)).strip()
                if joined_text and detect_injection_labels(joined_text) and not detect_injection_labels(spaced_text):
                    current_lines.append(joined_text)
                    extracted_element_ids.add(id(el))
                elif spaced_text:
                    current_lines.append(spaced_text)
                    extracted_element_ids.add(id(el))
                continue

            # Capture direct text inside div/section/article cards not wrapped in <p>/<li>/<dl>.
            if el.name in {"div", "section", "article", "span", "strong"}:
                direct_text = " ".join(
                    _WS_RE.sub(" ", str(child)).strip()
                    for child in el.children
                    if isinstance(child, NavigableString)
                ).strip()
                if len(direct_text) >= 24:
                    current_lines.append(direct_text)

        flush_section()

        return slices, warnings, doc_date, page_title, has_pagination, hidden_injection, injection_labels

    def _extract_html(self, page: FetchedPage) -> tuple[list[ExtractedSlice], list[WarningItem], str | None, str | None]:
        charset = page.encoding or "utf-8"
        if "charset=" in (page.content_type or ""):
            charset = page.content_type.split("charset=", 1)[1].split(";", 1)[0].strip().strip('"') or "utf-8"
        try:
            html = page.body.decode(charset, errors="replace")
        except LookupError:
            html = page.body.decode("utf-8", errors="replace")

        canonical_url = normalize_url(page.final_url)
        used_ids: set[str] = set()
        seen_hashes: set[str] = set()

        slices, warnings, doc_date, page_title, has_pagination, hidden_inj, inj_labels = self._parse_single_html(
            html,
            canonical_url=canonical_url,
            last_modified=page.last_modified,
            used_ids=used_ids,
            seen_content_hashes=seen_hashes,
        )

        suspicious_links = inspect_suspicious_links_in_html(html, base_url=page.final_url)
        if suspicious_links:
            warnings.append(
                WarningItem(
                    code="injection" if any(f in suspicious_links for f in ("unsafe_scheme", "hidden_anchor", "unsafe_redirect_target")) else "other",
                    detail=(
                        "Suspicious link pattern(s) detected in HTML ("
                        + ", ".join(suspicious_links[:4])
                        + "); do not follow blindly."
                    )[:300],
                )
            )

        extra_pages: list[tuple[str, bytes]] = list(getattr(page, "extra_pages", []) or [])
        if extra_pages:
            for idx, (extra_url, extra_body) in enumerate(extra_pages, start=2):
                try:
                    extra_html = extra_body.decode(charset, errors="replace")
                except LookupError:
                    extra_html = extra_body.decode("utf-8", errors="replace")
                more_slices, _, _, _, _, extra_inj, extra_labels = self._parse_single_html(
                    extra_html,
                    canonical_url=normalize_url(extra_url),
                    last_modified=None,
                    used_ids=used_ids,
                    seen_content_hashes=seen_hashes,
                    page_label_prefix=f"Page {idx}",
                    thread_title_override=page_title,
                )
                slices.extend(more_slices)
                if extra_inj:
                    hidden_inj = True
                    inj_labels.extend(extra_labels)

        if getattr(page, "pagination_truncated", False):
            warnings.append(
                WarningItem(
                    code="partial",
                    detail="Pagination limit reached; additional pages may contain more content.",
                )
            )
        elif has_pagination and not extra_pages:
            warnings.append(
                WarningItem(
                    code="partial",
                    detail="Pagination controls detected; additional pages may contain more content.",
                )
            )

        if hidden_inj:
            unique_labels = list(dict.fromkeys(inj_labels))
            warnings.append(
                WarningItem(
                    code="injection",
                    detail=(
                        "Hidden HTML content or comment directives stripped ("
                        + ", ".join(unique_labels[:4])
                        + ")."
                    )[:300],
                )
            )

        # Fallback if HTML yielded zero slices.
        if not slices:
            soup = BeautifulSoup(html, "html.parser")
            _strip_hidden_and_boilerplate(soup)
            fallback_text = _WS_RE.sub(" ", soup.get_text(" ", strip=True)).strip()
            if fallback_text:
                fb_chunks = _split_oversized_text(
                    fallback_text,
                    max_chars=_MAX_SECTION_CHARS,
                    hard_max=_HARD_MAX_SLICE_CHARS,
                )
                for idx, chunk in enumerate(fb_chunks, start=1):
                    hint = page_title or "content"
                    if len(fb_chunks) > 1:
                        hint = f"{hint}-part-{idx}"
                    sid = _make_deterministic_slice_id(
                        hint, used_ids, canonical_url=canonical_url, content_sig=chunk
                    )
                    slices.append(
                        ExtractedSlice(
                            slice_id=sid,
                            kind="section",
                            title=(
                                f"{(page_title or 'Main content')[:185]} (Part {idx})"
                                if len(fb_chunks) > 1
                                else (page_title or "Main content")[:200]
                            ),
                            content=chunk,
                            tokens=estimate_tokens(chunk),
                            date=extract_iso_date(chunk) or doc_date,
                        )
                    )
            elif not page.login_detected and not page.requires_browser:
                warnings.append(WarningItem(code="other", detail="Page contains no extractable content."))

        if not hidden_inj:
            combined_visible = "\n".join(s.content[:1500] for s in slices[:15])
            scan_res = PromptInjectionFilter().scan(combined_visible)
            if scan_res.injection_detected:
                warnings.extend(scan_res.warnings)

        return slices, warnings, doc_date, page_title

    def _extract_plain_text(
        self, text: str, doc_date: str | None, *, canonical_url: str = ""
    ) -> list[ExtractedSlice]:
        if not text:
            return []

        # Detect RSS/Atom XML feeds and split cleanly into bounded item slices (never one giant feed).
        stripped = text.lstrip()
        if stripped.startswith("<?xml") or "<rss" in stripped[:300].lower() or "<feed" in stripped[:300].lower():
            import warnings as _warnings
            from bs4 import XMLParsedAsHTMLWarning

            with _warnings.catch_warnings():
                _warnings.simplefilter("ignore", XMLParsedAsHTMLWarning)
                soup = BeautifulSoup(text, "html.parser")
            items = soup.find_all(["item", "entry"])
            if items:
                rss_slices: list[ExtractedSlice] = []
                used_ids: set[str] = set()
                for idx, item in enumerate(items[:100], start=1):
                    t_el = item.find("title")
                    title = _WS_RE.sub(" ", t_el.get_text(" ", strip=True)).strip() if t_el else f"Feed Item {idx}"
                    desc_el = item.find(["description", "summary", "content:encoded", "content"])
                    raw_desc = desc_el.get_text(" ", strip=True) if desc_el else item.get_text(" ", strip=True)
                    clean_desc = _WS_RE.sub(" ", raw_desc).strip()
                    pub_el = item.find(["pubdate", "published", "updated"])
                    item_date = extract_iso_date(pub_el.get_text(" ", strip=True) if pub_el else "") or extract_iso_date(clean_desc) or doc_date
                    parts = _split_oversized_text(clean_desc, max_chars=_MAX_SECTION_CHARS, hard_max=_HARD_MAX_SLICE_CHARS)
                    for p_idx, part in enumerate(parts, start=1):
                        if not part.strip():
                            continue
                        s_title = f"{title[:175]} (Part {p_idx})" if len(parts) > 1 else title[:200]
                        sid = _make_deterministic_slice_id(
                            f"item-{idx}-{title[:40]}" + (f"-p{p_idx}" if len(parts) > 1 else ""),
                            used_ids,
                            canonical_url=canonical_url,
                            content_sig=part,
                        )
                        rss_slices.append(
                            ExtractedSlice(
                                slice_id=sid,
                                kind="section",
                                title=s_title,
                                content=part,
                                tokens=estimate_tokens(part),
                                date=item_date,
                            )
                        )
                if rss_slices:
                    return rss_slices

        paragraphs = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
        if not paragraphs:
            return []
        slices: list[ExtractedSlice] = []
        used_ids = set()
        chunk: list[str] = []
        chunk_len = 0
        chunk_idx = 1

        def flush() -> None:
            nonlocal chunk, chunk_len, chunk_idx
            body = "\n\n".join(chunk).strip()
            if not body:
                return
            parts = _split_oversized_text(
                body,
                max_chars=_MAX_SECTION_CHARS,
                hard_max=_HARD_MAX_SLICE_CHARS,
            ) if len(body) > _HARD_MAX_SLICE_CHARS else [body]
            for p_idx, part in enumerate(parts, start=1):
                label = f"Section {chunk_idx}" + (f" (Part {p_idx})" if len(parts) > 1 else "")
                hint = f"section-{chunk_idx}" + (f"-part-{p_idx}" if len(parts) > 1 else "")
                sid = _make_deterministic_slice_id(
                    hint, used_ids, canonical_url=canonical_url, content_sig=part
                )
                slices.append(
                    ExtractedSlice(
                        slice_id=sid,
                        kind="section",
                        title=label,
                        content=part,
                        tokens=estimate_tokens(part),
                        date=extract_iso_date(part) or doc_date,
                    )
                )
            chunk = []
            chunk_len = 0
            chunk_idx += 1

        for para in paragraphs:
            if chunk and chunk_len + len(para) > 2000:
                flush()
            chunk.append(para)
            chunk_len += len(para)
        flush()
        return slices

    def rank_slices(
        self,
        slices: list[ExtractedSlice],
        query: str,
        *,
        max_outline: int | None = None,
        compact: bool = False,
    ) -> list[SliceSummary]:
        """Rank extracted slices using BM25+IDF, phrases, structured evidence, and boilerplate demotion.

        When `compact=True`, selects a high-signal diverse top-K outline (default
        `_DEFAULT_COMPACT_OUTLINE_K`, expanding up to `40` when many slices have strong
        query relevance) instead of returning hundreds of low-value boilerplate stubs.
        """
        if not slices:
            return []

        q_tokens = _tokenize_for_outline(query)
        q_lower = (query or "").lower()
        wants_boilerplate = any(
            w in q_lower
            for w in ("source", "sources", "reference", "references", "author", "citation", "faq", "fine print")
        )
        wants_table = bool(_QUERY_TABLE_RE.search(q_lower))
        wants_recall = bool(_QUERY_RECALL_RE.search(q_lower))
        wants_legal = bool(_QUERY_LEGAL_RE.search(q_lower))
        wants_dissent = any(w in q_lower for w in ("dissent", "dissenting", "concur", "concurring"))
        wants_facts = any(w in q_lower for w in ("facts", "background", "procedural history"))
        wants_reviews = bool(_QUERY_REVIEW_RE.search(q_lower))
        wants_fin_stmt = bool(_QUERY_FIN_STMT_RE.search(q_lower))
        wants_acct_policy = "accounting polic" in q_lower or "note 1" in q_lower
        query_years = set(_YEAR_4_RE.findall(query or ""))
        query_cases = {c.lower() for c in _LEGAL_CASE_NAME_RE.findall(query or "")}

        # Gate legal ranking strictly on genuine legal-opinion markers so non-legal pages
        # ("holding company", "food court") never receive inappropriate legal boosts.
        page_citation_hits = sum(1 for s in slices if _STRICT_LEGAL_CITATION_RE.search(s.content) or _STRICT_LEGAL_CITATION_RE.search(s.title))
        page_holding_hits = sum(1 for s in slices if _LEGAL_HOLDING_RE.search(s.content) or _PARTY_ARGUMENT_RE.search(s.content))
        is_legal_doc = page_citation_hits >= 1 or page_holding_hits >= 2

        corpus = [
            _tokenize_for_outline(f"{s.title} {s.title} {s.content[:5000]}")
            for s in slices
        ]
        bm25_scores = BM25Scorer().score_corpus(q_tokens, corpus) if q_tokens else [0.0] * len(slices)
        max_bm25 = max(bm25_scores) if bm25_scores else 0.0

        scored: list[tuple[tuple[float, int], ExtractedSlice, bool, bool, str]] = []
        for idx, s in enumerate(slices):
            raw_bm25 = bm25_scores[idx]
            norm_bm25 = (raw_bm25 / max_bm25) * 6.0 if max_bm25 > 0 else 0.0
            phrase_bonus = _phrase_overlap_bonus(query, s.title, s.content)
            has_relevance = raw_bm25 > 0.0 or phrase_bonus > 0.0 or not q_tokens
            coverage_bonus = 0.0
            if len(q_tokens) >= 2 and has_relevance:
                slice_tok_set = set(_tokenize_for_outline(f"{s.title} {s.content[:5000]}"))
                distinct_hits = sum(1 for qt in set(q_tokens) if qt in slice_tok_set)
                cov_ratio = distinct_hits / len(set(q_tokens))
                if cov_ratio >= 0.65:
                    coverage_bonus = round(cov_ratio * 2.2, 4)

            # Structured numerical/legal/recall boost is gated on relevance so unrelated numbers don't dominate.
            evidence_bonus = _count_structured_evidence(f"{s.title}\n{s.content[:5000]}", query) if (has_relevance and (not wants_legal or is_legal_doc or not any(w in q_lower for w in ("holding", "court")))) else 0.0

            kind_bonus = 0.0
            if s.kind == "table":
                if wants_table and has_relevance:
                    kind_bonus += 2.4
                elif has_relevance:
                    kind_bonus += 0.9
                # Prefer table chunks whose data rows actually contain the queried identifiers/values
                # rather than only matching the broad repeated table caption/header.
                if q_tokens and has_relevance:
                    data_lines = [
                        ln for ln in s.content.splitlines()
                        if ln.startswith("|") and "---" not in ln
                    ][1:]
                    if data_lines:
                        data_text = " ".join(data_lines).lower()
                        row_hits = sum(1 for t in q_tokens if t in data_text)
                        if row_hits > 0:
                            kind_bonus += min(2.0, 0.75 * row_hits)
            elif s.kind == "chart" and has_relevance:
                kind_bonus += 0.8

            # Provenance separation: official notices vs reviews; judicial holdings vs arguments/headnotes.
            provenance_adj = 0.0
            legal_tag = ""
            if wants_recall and not is_legal_doc:
                if s.provenance == "notice":
                    provenance_adj += 2.5
                elif s.provenance == "review":
                    provenance_adj -= 2.0
            elif wants_legal and is_legal_doc and has_relevance:
                has_holding_sent = bool(_LEGAL_HOLDING_RE.search(s.content))
                has_neg_holding = bool(_NEGATIVE_HOLDING_RE.search(s.content))
                has_party_arg = bool(_PARTY_ARGUMENT_RE.search(s.content))
                is_headnote = bool(_LEGAL_HEADNOTE_HEADING_RE.search(s.title))
                is_facts = bool(_LEGAL_FACTS_HEADING_RE.search(s.title))
                is_dissent = bool(_LEGAL_DISSENT_CONCUR_HEADING_RE.search(s.title))
                is_arg_heading = bool(_LEGAL_ARGUMENT_HEADING_RE.search(s.title))

                if is_headnote and not (has_holding_sent and "syllabus" in s.title.lower()):
                    provenance_adj -= 1.8
                    legal_tag = " [Headnote]"
                elif is_dissent and not wants_dissent:
                    provenance_adj -= 0.9
                elif is_facts and not wants_facts:
                    provenance_adj -= 0.8
                elif has_holding_sent:
                    provenance_adj += 2.4
                    if has_neg_holding:
                        provenance_adj += 0.5
                        legal_tag = " [Limiting/Negative Holding]"
                    else:
                        legal_tag = " [Holding]"
                elif is_arg_heading or has_party_arg:
                    provenance_adj -= 1.6
                    legal_tag = " [Party Argument]"
                elif _LEGAL_HOLDING_HEADING_RE.search(s.title):
                    provenance_adj += 1.3
                elif _LEGAL_REASONING_HEADING_RE.search(s.title):
                    provenance_adj += 0.6

                # Multi-case safety: penalize slices citing a different case when query names one.
                if query_cases:
                    slice_text_l = f"{s.title} {s.content}".lower()
                    if not any(qc in slice_text_l for qc in query_cases):
                        slice_cases = {c.lower() for c in _LEGAL_CASE_NAME_RE.findall(s.content)}
                        if slice_cases:
                            provenance_adj -= 1.2

            # Demote generic boilerplate headings (unless query explicitly asks for them).
            is_boilerplate = not wants_boilerplate and bool(_BOILERPLATE_HEADING_RE.search(s.title))
            boilerplate_pen = 3.5 if is_boilerplate else 0.0

            # Year-exact scoring: prefer table/section chunks matching queried 4-digit year(s)
            # and demote table chunks explicitly labeled for a different year (e.g. 2008 vs 1992).
            year_adj = 0.0
            if query_years:
                slice_years = set(_YEAR_4_RE.findall(f"{s.title} {s.content[:600]}"))
                if slice_years & query_years:
                    year_adj += 2.0 if s.kind == "table" else 1.2
                elif slice_years and s.kind == "table":
                    year_adj -= 2.2

            # Financial-statement precision: demote Index/TOC tables, boost numeric statement tables,
            # separate Balance Sheet queries from Cash Flows / Fair Value notes,
            # and demote Note 1 accounting policies unless explicitly requested.
            fin_adj = 0.0
            if wants_fin_stmt and not wants_acct_policy:
                wants_index = any(w in q_lower for w in ("index", "table of contents", "contents"))
                wants_balance_sheet = bool(
                    re.search(
                        r"\b(?:balance\s+sheet|financial\s+position|property,?\s+plant\s+and\s+equipment|"
                        r"pp&e|goodwill|inventories|total\s+assets|current\s+assets|liabilities|"
                        r"shareholders'?\s+equity|stockholders'?\s+equity|deferred\s+tax)\b",
                        q_lower,
                    )
                ) and not bool(re.search(r"\b(?:cash\s+flow|operating\s+activities|fair\s+value)\b", q_lower))
                is_fin_toc = (
                    s.kind == "table"
                    and not wants_index
                    and (
                        bool(_FIN_TOC_TABLE_RE.search(s.content[:400]))
                        or (
                            bool(re.search(r"\|\s*page\s*\|", s.content[:400], re.IGNORECASE))
                            and not _FIN_NUMERIC_AMOUNT_RE.search(s.content)
                        )
                    )
                )
                if is_fin_toc:
                    fin_adj -= 4.0
                elif s.kind == "table" and _FIN_NUMERIC_AMOUNT_RE.search(s.content):
                    if wants_balance_sheet and re.search(
                        r"\b(?:cash\s+flows?\s*[–—-]?\s*operating\s+activities|net\s+cash\s+provided\s+by|"
                        r"reconcile\s+net\s+(?:earnings|income)\s+to\s+net\s+cash)\b",
                        s.content,
                        re.IGNORECASE,
                    ):
                        fin_adj -= 2.8
                    elif wants_balance_sheet and re.search(
                        r"\b(?:fair\s+value\s*\|\s*total\s+losses|total\s+losses|level\s+1\s*\|\s*level\s+2)\b",
                        s.content,
                        re.IGNORECASE,
                    ):
                        fin_adj -= 2.4
                    elif wants_balance_sheet and re.search(
                        r"\b(?:consolidated\s+(?:balance\s+sheets?|statements?\s+of\s+financial\s+position)|"
                        r"total\s+assets|total\s+current\s+assets|property,?\s+plant\s+and\s+equipment,\s*net)\b",
                        f"{s.title} {s.content}",
                        re.IGNORECASE,
                    ):
                        fin_adj += 2.8
                    elif _FIN_STMT_SLICE_RE.search(f"{s.title} {s.content[:300]}"):
                        fin_adj += 2.4
                    elif re.search(
                        r"\b(?:total\s+net\s+sales|total\s+revenue|net\s+income|total\s+assets|"
                        r"total\s+liabilities|operating\s+activities|shareholders'?\s+equity|"
                        r"stockholders'?\s+equity|gross\s+margin|operating\s+income)\b",
                        s.content,
                        re.IGNORECASE,
                    ):
                        fin_adj += 1.6
                    elif _ACCOUNTING_POLICY_SLICE_RE.search(s.title):
                        fin_adj -= 1.4
                elif _FIN_STMT_SLICE_RE.search(f"{s.title} {s.content[:240]}"):
                    fin_adj += 0.8
                elif _ACCOUNTING_POLICY_SLICE_RE.search(s.title):
                    fin_adj -= 1.4

            # Gently demote tiny heading-only/stub fragments.
            length_pen = 1.0 if len(s.content.strip()) < 25 else 0.0

            total = (
                norm_bm25
                + phrase_bonus
                + coverage_bonus
                + evidence_bonus
                + kind_bonus
                + provenance_adj
                + year_adj
                + fin_adj
                - boilerplate_pen
                - length_pen
            )
            scored.append(((-round(total, 6), idx), s, has_relevance, is_boilerplate, legal_tag))

        scored.sort(key=lambda pair: pair[0])

        tag_by_id = {s.slice_id: tag for _, s, _, _, tag in scored}

        if compact:
            target_k = max(1, max_outline or _DEFAULT_COMPACT_OUTLINE_K)
            ceiling_k = min(200, max(target_k, 20))
            max_reviews_in_outline = 5 if wants_reviews else 2
            review_count = 0
            seen_norm_bodies: set[str] = set()
            selected: list[ExtractedSlice] = []
            selected_ids: set[str] = set()

            # 1. Include unique, non-boilerplate relevant slices up to target_k (expand up to ceiling_k if strongly relevant).
            for key, s, has_rel, is_bp, _ in scored:
                if is_bp:
                    continue
                if s.provenance == "review":
                    if review_count >= max_reviews_in_outline:
                        continue
                # Hash full normalized body so exact/near-duplicate slices collapse while
                # distinct parts of a long multi-part section or table are NEVER dropped.
                norm_body = _WS_RE.sub(" ", s.content.lower()).strip()
                body_sig = hashlib.sha1(norm_body.encode("utf-8")).hexdigest()[:16] if norm_body else ""
                if body_sig and body_sig in seen_norm_bodies:
                    continue

                if len(selected) < target_k:
                    if has_rel or len(selected) < min(target_k, 4):
                        selected.append(s)
                        selected_ids.add(s.slice_id)
                        if body_sig:
                            seen_norm_bodies.add(body_sig)
                        if s.provenance == "review":
                            review_count += 1
                elif len(selected) < ceiling_k and has_rel and (-key[0]) >= 3.5:
                    selected.append(s)
                    selected_ids.add(s.slice_id)
                    if body_sig:
                        seen_norm_bodies.add(body_sig)
                    if s.provenance == "review":
                        review_count += 1

            # 2. Preserve kind diversity: ensure top relevant table & chart slices survive top-K.
            for kind_name in ("table", "chart"):
                if any(s.kind == kind_name for s in selected):
                    continue
                for _, s, has_rel, is_bp, _ in scored:
                    if not is_bp and has_rel and s.kind == kind_name and s.slice_id not in selected_ids:
                        if len(selected) >= target_k and len(selected) > 2:
                            for rev_i in range(len(selected) - 1, 0, -1):
                                if selected[rev_i].kind == "section":
                                    selected_ids.discard(selected[rev_i].slice_id)
                                    selected[rev_i] = s
                                    selected_ids.add(s.slice_id)
                                    break
                        else:
                            selected.append(s)
                            selected_ids.add(s.slice_id)
                        break

            # 2b. Preserve multi-perspective diversity (finance/pricing, engineering/limits, security)
            # when a query explicitly asks for multiple perspectives or a cross-functional review.
            if any(k in q_lower for k in ("cross-functional", "finance", "security")) and (
                sum(1 for k in ("finance", "pricing", "engineering", "security", "cross-functional") if k in q_lower) >= 2
                or "cross-functional" in q_lower
            ):
                perspective_patterns = [
                    re.compile(r"\b(?:pric(?:e|ing)|cost|billing|free\s+tier|gb-?seconds?|finance)\b", re.IGNORECASE),
                    re.compile(r"\b(?:limit|timeout|memory|concurrency|cold\s+start|runtime|cpu|architecture|engineering)\b", re.IGNORECASE),
                    re.compile(r"\b(?:security|isolation|iam|vpc|sandbox|encrypt|compliance|auth)\b", re.IGNORECASE),
                ]
                for pat in perspective_patterns:
                    if any(pat.search(f"{s.title} {s.content[:1200]}") for s in selected):
                        continue
                    for _, s, _has_rel, is_bp, _ in scored:
                        if not is_bp and s.slice_id not in selected_ids and pat.search(f"{s.title} {s.content[:1200]}"):
                            if len(selected) < ceiling_k:
                                selected.append(s)
                                selected_ids.add(s.slice_id)
                            break

            # 3. Fallback if query matched zero non-boilerplate slices.
            if not selected:
                for _, s, _, _, _ in scored[: min(target_k, 6)]:
                    selected.append(s)

            rank_pos = {s.slice_id: pos for pos, (_, s, _, _, _) in enumerate(scored)}
            selected.sort(key=lambda s: rank_pos[s.slice_id])
            chosen = selected[:200]
        else:
            chosen = [s for _, s, _, _, _ in scored[:200]]

        def _fmt_title(sl: ExtractedSlice) -> str:
            t = tag_by_id.get(sl.slice_id, "")
            if t and t.lower() not in sl.title.lower():
                return (sl.title + t)[:200]
            return sl.title

        return [
            SliceSummary(
                slice_id=s.slice_id,
                kind=s.kind,
                title=_fmt_title(s),
                tokens=s.tokens,
            )
            for s in chosen
        ]

    def build_outline(self, page: FetchedPage, query: str) -> PageOutline:
        slices, warnings, meta = self.extract_all(page)
        summaries = self.rank_slices(slices, query)
        return PageOutline(
            url=page.url,
            slices=summaries,
            warnings=warnings,
            metadata=meta,
        )

    def extract_slice(self, page: FetchedPage, slice_id: str) -> ExtractedContent | None:
        slices, warnings, meta = self.extract_all(page)
        for item in slices:
            if item.slice_id == slice_id:
                combined_warnings = list(warnings) + list(item.warnings)
                return ExtractedContent(
                    slice_id=item.slice_id,
                    kind=item.kind,
                    content=item.content,
                    date=item.date or meta.published_date,
                    warnings=combined_warnings,
                    metadata=meta,
                )
        return None
