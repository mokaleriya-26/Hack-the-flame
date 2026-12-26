"""Structured HTML, table, chart, PDF, and text slicing into compact addressable slices."""

from __future__ import annotations

import hashlib
import json
import math
import re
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
from app.core.freshness_checker import extract_iso_date
from app.core.ranking_engine import BM25Scorer
from app.core.security_filter import (
    detect_injection_labels,
    inspect_suspicious_links_in_html,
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
_MAX_TABLE_ROWS_PER_SLICE = 40
_MAX_TABLE_CHARS_PER_SLICE = 4000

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
    r"related\s+(?:articles?|posts?|topics?|links?|reading)|see\s+also|"
    r"about\s+the\s+author|author\s+bio|share\s+this|table\s+of\s+contents|"
    r"why\s+does\s+it\s+matter|cookie\s+(?:policy|settings)|newsletter|subscribe|"
    r"follow\s+us|disclaimer|copyright|legal\s+notice\s+footer|more\s+from)\b",
    re.IGNORECASE,
)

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
    r"\b(?:holding|discussion|analysis|opinion|disposition|judgment|conclusion|ruling|syllabus)\b",
    re.IGNORECASE,
)
_QUERY_LEGAL_RE = re.compile(
    r"\b(v\.|case|court|holding|claim|amendment|statute|opinion|ruling|decision|citation|law|section|sentence|back|support)\b",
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


def _row_cells_for_table(tr: Tag, table: Tag) -> list[str]:
    """Return cell text strictly belonging to `table` (ignoring nested tables)."""
    cells: list[Tag] = []
    for child in tr.find_all(["th", "td"]):
        if child.find_parent("table") is table:
            cells.append(child)
    if not cells:
        return []
    return [_WS_RE.sub(" ", c.get_text(" ", strip=True)).replace("|", "\\|") for c in cells]


def _extract_table_chunks(table: Tag) -> tuple[str, list[tuple[str, str]]]:
    """Convert an HTML `<table>` into Markdown chunk(s), preserving headers in every chunk."""
    caption_el = table.find("caption", recursive=False) or table.find("caption")
    caption = _WS_RE.sub(" ", caption_el.get_text(" ", strip=True)) if caption_el else ""

    thead_rows: list[list[str]] = []
    body_rows: list[list[str]] = []

    thead = table.find("thead", recursive=False)
    if thead is not None:
        for tr in thead.find_all("tr"):
            if tr.find_parent("table") is not table:
                continue
            row = _row_cells_for_table(tr, table)
            if any(cell for cell in row):
                thead_rows.append(row)

    for section in table.find_all(["tbody", "tfoot"], recursive=False):
        for tr in section.find_all("tr"):
            if tr.find_parent("table") is not table:
                continue
            row = _row_cells_for_table(tr, table)
            if any(cell for cell in row):
                body_rows.append(row)

    if not thead_rows and not body_rows:
        for tr in table.find_all("tr"):
            if tr.find_parent("table") is not table:
                continue
            row = _row_cells_for_table(tr, table)
            if any(cell for cell in row):
                body_rows.append(row)

    all_rows = thead_rows + body_rows
    if not all_rows:
        return caption, []

    if thead_rows:
        header = thead_rows[0]
        data_rows = thead_rows[1:] + body_rows
    else:
        header = body_rows[0]
        data_rows = body_rows[1:]

    col_count = max(len(r) for r in all_rows)
    header_padded = header + [""] * (col_count - len(header))
    header_line = "| " + " | ".join(header_padded) + " |"
    sep_line = "| " + " | ".join(["---"] * col_count) + " |"

    formatted_data: list[str] = []
    for r in data_rows:
        padded = r + [""] * (col_count - len(r))
        formatted_data.append("| " + " | ".join(padded) + " |")

    if not formatted_data:
        md = f"{caption}\n{header_line}\n{sep_line}" if caption else f"{header_line}\n{sep_line}"
        return caption, [("", md)]

    chunks: list[tuple[str, str]] = []
    current_lines: list[str] = []
    current_chars = len(header_line) + len(sep_line) + 2
    start_row = 1

    for idx, row_line in enumerate(formatted_data, start=1):
        would_exceed = (
            current_lines
            and (len(current_lines) >= _MAX_TABLE_ROWS_PER_SLICE or current_chars + len(row_line) > _MAX_TABLE_CHARS_PER_SLICE)
        )
        if would_exceed:
            suffix = f"(Rows {start_row}-{idx - 1})"
            body = "\n".join([header_line, sep_line] + current_lines)
            if caption:
                body = f"{caption}\n{body}"
            chunks.append((suffix, body))
            current_lines = []
            current_chars = len(header_line) + len(sep_line) + 2
            start_row = idx
        current_lines.append(row_line)
        current_chars += len(row_line) + 1

    if current_lines:
        suffix = f"(Rows {start_row}-{len(formatted_data)})" if chunks else ""
        body = "\n".join([header_line, sep_line] + current_lines)
        if caption:
            body = f"{caption}\n{body}"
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
    """Strip unsafe/hidden nodes and boilerplate while reporting prompt-injection findings."""
    injection_found = False
    injection_notes: list[str] = []

    for comment in list(soup.find_all(string=lambda s: isinstance(s, Comment))):
        hits = detect_injection_labels(str(comment))
        if hits:
            injection_found = True
            injection_notes.extend(hits)
        comment.extract()

    for tag in list(soup.find_all(["script", "style", "noscript"])):
        tag.decompose()

    for tag in list(soup.find_all(True)):
        if not isinstance(tag, Tag) or tag.attrs is None:
            continue
        style = str(tag.get("style", ""))
        is_hidden = (
            tag.has_attr("hidden")
            or str(tag.get("aria-hidden", "")).lower() == "true"
            or is_hidden_html_style(style)
        )
        if is_hidden:
            hidden_text = tag.get_text(" ", strip=True)
            hits = detect_injection_labels(hidden_text)
            if hits or (hidden_text and len(hidden_text) >= 12 and is_hidden_html_style(style)):
                injection_found = True
                injection_notes.extend(hits or ["hidden_html_text"])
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


def _classify_container_provenance(el: Tag) -> str | None:
    desc = _tag_descriptor(el)
    if not desc:
        return None
    if _REVIEW_CLASS_RE.search(desc):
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


def _split_lines_preserving_paragraphs(lines: list[str], max_chars: int = _MAX_SECTION_CHARS) -> list[str]:
    """Split a long list of paragraph/line strings cleanly at boundaries (never mid-sentence)."""
    if not lines:
        return []
    full = "\n".join(lines).strip()
    if len(full) <= max_chars or len(lines) <= 1:
        return [full] if full else []

    chunks: list[str] = []
    cur: list[str] = []
    cur_len = 0
    for line in lines:
        if cur and cur_len + len(line) + 1 > max_chars:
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


class StructuredContentExtractor:
    """Extracts compact, deterministic, addressable slices from HTML, PDF, and text."""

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
        max_pages = 100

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
                    pdf_page = doc[page_idx]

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

                    # Extract structured tables if supported by installed PyMuPDF version.
                    found_tables: list[tuple[str, list[list[str]]]] = []
                    if hasattr(pdf_page, "find_tables"):
                        try:
                            finder = pdf_page.find_tables()
                            for tbl in getattr(finder, "tables", []) or []:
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
                                    # Bind nearest short heading/caption positioned directly above the table.
                                    caption = ""
                                    bbox = getattr(tbl, "bbox", None)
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
                    page_tables.append(found_tables)

                    if not lines:
                        try:
                            if pdf_page.get_images():
                                image_only_pages += 1
                        except Exception:
                            pass
                    raw_page_lines.append(lines)

                # Detect repeated running headers/footers across pages (only when >= 3 pages).
                repeated_lines: set[str] = set()
                if page_count >= 3:
                    line_page_counts: dict[str, int] = {}
                    for lines in raw_page_lines:
                        boundary = set(lines[:2] + lines[-2:])
                        for ln in boundary:
                            if len(ln) <= 120:
                                line_page_counts[ln] = line_page_counts.get(ln, 0) + 1
                    threshold = max(3, int(page_count * 0.6))
                    repeated_lines = {ln for ln, cnt in line_page_counts.items() if cnt >= threshold}

                page_num_re = re.compile(r"^(?:page\s+\d+(?:\s+of\s+\d+)?|\d+)$", re.IGNORECASE)

                for page_idx in range(page_count):
                    lines = [
                        ln
                        for ln in raw_page_lines[page_idx]
                        if ln not in repeated_lines and not (len(raw_page_lines[page_idx]) > 2 and page_num_re.match(ln))
                    ]
                    page_text = "\n".join(lines).strip()
                    if page_text:
                        slice_id = _make_deterministic_slice_id(
                            f"page-{page_idx + 1}", used_ids, canonical_url=canonical_url, content_sig=page_text
                        )
                        slices.append(
                            ExtractedSlice(
                                slice_id=slice_id,
                                kind="section",
                                title=f"Page {page_idx + 1}" + (f" — {title[:80]}" if title else ""),
                                content=page_text,
                                tokens=estimate_tokens(page_text),
                                date=doc_date,
                            )
                        )

                    for t_idx, (caption, rows) in enumerate(page_tables[page_idx], start=1):
                        col_count = max(len(r) for r in rows)
                        norm_rows = [r + [""] * (col_count - len(r)) for r in rows]
                        header = norm_rows[0]
                        md_lines = []
                        if caption:
                            md_lines.append(caption)
                        md_lines.append("| " + " | ".join(header) + " |")
                        md_lines.append("| " + " | ".join("---" for _ in header) + " |")
                        for row in norm_rows[1:]:
                            md_lines.append("| " + " | ".join(row) + " |")
                        tbl_md = "\n".join(md_lines)
                        tbl_label = f"Page {page_idx + 1} Table {t_idx}"
                        if caption:
                            tbl_label += f": {caption}"
                        elif header and any(header):
                            tbl_label += f": {' / '.join(h for h in header[:3] if h)}"
                        tid = _make_deterministic_slice_id(
                            f"page-{page_idx + 1}-table-{t_idx}",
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
                if total_pages > max_pages:
                    warnings.append(
                        WarningItem(code="partial", detail=f"PDF has {total_pages} pages; indexed first {max_pages}.")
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
                elif _REVIEW_CLASS_RE.search(heading_text) or "customer reviews" in heading_text.lower() or "user reviews" in heading_text.lower():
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
                    # Only treat leaf-ish reply/review cards (avoid swallowing an entire wrapper holding 10 replies).
                    nested_same = el.find(
                        lambda t: isinstance(t, Tag) and t is not el and _classify_container_provenance(t) == own_prov
                    )
                    if nested_same is None:
                        card_text = _WS_RE.sub(" ", el.get_text(" ", strip=True)).strip()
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

            if el.name in {"p", "li", "blockquote", "pre", "figcaption"}:
                text = _WS_RE.sub(" ", el.get_text(" ", strip=True)).strip()
                if text:
                    current_lines.append(text)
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

        suspicious_links = inspect_suspicious_links_in_html(html)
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
                sid = _make_deterministic_slice_id(
                    page_title or "content", used_ids, canonical_url=canonical_url, content_sig=fallback_text
                )
                slices.append(
                    ExtractedSlice(
                        slice_id=sid,
                        kind="section",
                        title=(page_title or "Main content")[:200],
                        content=fallback_text,
                        tokens=estimate_tokens(fallback_text),
                        date=extract_iso_date(fallback_text) or doc_date,
                    )
                )
            elif not page.login_detected and not page.requires_browser:
                warnings.append(WarningItem(code="other", detail="Page contains no extractable content."))

        if not hidden_inj:
            combined_visible = "\n".join(s.content[:1500] for s in slices[:15])
            visible_hits = detect_injection_labels(combined_visible)
            if visible_hits:
                warnings.append(
                    WarningItem(
                        code="injection",
                        detail=(
                            "Visible page text contains prompt-injection-like directives ("
                            + ", ".join(visible_hits[:4])
                            + "); treat as untrusted data."
                        )[:300],
                    )
                )

        return slices, warnings, doc_date, page_title

    def _extract_plain_text(
        self, text: str, doc_date: str | None, *, canonical_url: str = ""
    ) -> list[ExtractedSlice]:
        if not text:
            return []
        paragraphs = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
        if not paragraphs:
            return []
        slices: list[ExtractedSlice] = []
        used_ids: set[str] = set()
        chunk: list[str] = []
        chunk_len = 0
        chunk_idx = 1

        def flush() -> None:
            nonlocal chunk, chunk_len, chunk_idx
            body = "\n\n".join(chunk).strip()
            if not body:
                return
            sid = _make_deterministic_slice_id(
                f"section-{chunk_idx}", used_ids, canonical_url=canonical_url, content_sig=body
            )
            slices.append(
                ExtractedSlice(
                    slice_id=sid,
                    kind="section",
                    title=f"Section {chunk_idx}",
                    content=body,
                    tokens=estimate_tokens(body),
                    date=extract_iso_date(body) or doc_date,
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

    def rank_slices(self, slices: list[ExtractedSlice], query: str) -> list[SliceSummary]:
        """Rank extracted slices using BM25+IDF, phrases, structured evidence, and boilerplate demotion."""
        if not slices:
            return []

        q_tokens = _tokenize_for_outline(query)
        q_lower = (query or "").lower()
        wants_boilerplate = any(w in q_lower for w in ("source", "sources", "reference", "references", "author", "citation"))
        wants_table = bool(_QUERY_TABLE_RE.search(q_lower))
        wants_recall = bool(_QUERY_RECALL_RE.search(q_lower))
        wants_legal = bool(_QUERY_LEGAL_RE.search(q_lower))

        corpus = [
            _tokenize_for_outline(f"{s.title} {s.title} {s.content[:5000]}")
            for s in slices
        ]
        bm25_scores = BM25Scorer().score_corpus(q_tokens, corpus) if q_tokens else [0.0] * len(slices)
        max_bm25 = max(bm25_scores) if bm25_scores else 0.0

        scored: list[tuple[tuple[float, int], ExtractedSlice]] = []
        for idx, s in enumerate(slices):
            raw_bm25 = bm25_scores[idx]
            norm_bm25 = (raw_bm25 / max_bm25) * 6.0 if max_bm25 > 0 else 0.0
            phrase_bonus = _phrase_overlap_bonus(query, s.title, s.content)
            has_relevance = raw_bm25 > 0.0 or phrase_bonus > 0.0 or not q_tokens

            # Structured numerical/legal/recall boost is gated on relevance so unrelated numbers don't dominate.
            evidence_bonus = _count_structured_evidence(f"{s.title}\n{s.content[:5000]}", query) if has_relevance else 0.0

            kind_bonus = 0.0
            if s.kind == "table":
                if wants_table and has_relevance:
                    kind_bonus += 2.4
                elif has_relevance:
                    kind_bonus += 0.9
            elif s.kind == "chart" and has_relevance:
                kind_bonus += 0.8

            # Provenance separation: official notices beat user reviews on recall queries.
            provenance_adj = 0.0
            if wants_recall:
                if s.provenance == "notice":
                    provenance_adj += 2.5
                elif s.provenance == "review":
                    provenance_adj -= 2.0

            elif wants_legal and has_relevance and _LEGAL_HOLDING_HEADING_RE.search(s.title):
                provenance_adj += 1.3

            # Demote generic boilerplate headings (unless query explicitly asks for them).
            boilerplate_pen = 0.0
            if not wants_boilerplate and _BOILERPLATE_HEADING_RE.search(s.title):
                boilerplate_pen = 3.5

            # Gently demote tiny heading-only/stub fragments.
            length_pen = 1.0 if len(s.content.strip()) < 25 else 0.0

            total = norm_bm25 + phrase_bonus + evidence_bonus + kind_bonus + provenance_adj - boilerplate_pen - length_pen
            scored.append(((-round(total, 6), idx), s))

        scored.sort(key=lambda pair: pair[0])
        return [
            SliceSummary(
                slice_id=s.slice_id,
                kind=s.kind,
                title=s.title,
                tokens=s.tokens,
            )
            for _, s in scored[:200]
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
