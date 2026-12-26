"""Structured HTML, table, chart, PDF, and text slicing into compact addressable slices."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from typing import Protocol

from bs4 import BeautifulSoup, Comment, Tag

from app.api.schemas import (
    ExtractedContent,
    PageOutline,
    SliceKind,
    SliceSummary,
    SourceMetadata,
    WarningItem,
)
from app.core.freshness_checker import extract_iso_date
from app.core.security_filter import detect_injection_labels, is_hidden_html_style
from app.core.webpage_fetcher import FetchedPage
from app.utils.limits import estimate_tokens

_SLUG_RE = re.compile(r"[^a-z0-9]+")
_TOKEN_RE = re.compile(r"[A-Za-z0-9]{2,}")
_WS_RE = re.compile(r"\s+")
_MAX_SLICE_ID_LEN = 200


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


def _make_unique_slice_id(base: str, used: set[str], suffix_hint: str = "") -> str:
    candidate = _slugify(base, "slice")
    if candidate not in used:
        used.add(candidate)
        return candidate[:_MAX_SLICE_ID_LEN]
    digest = hashlib.sha1(f"{base}:{suffix_hint}:{len(used)}".encode("utf-8")).hexdigest()[:6]
    idx = 2
    while True:
        attempt = f"{candidate[:180]}-{idx}" if idx <= 5 else f"{candidate[:180]}-{digest}-{idx}"
        if attempt not in used:
            used.add(attempt)
            return attempt[:_MAX_SLICE_ID_LEN]
        idx += 1


def _table_to_markdown(table: Tag) -> tuple[str, str]:
    """Convert an HTML `<table>` into a compact Markdown table preserving rows & columns."""
    caption_el = table.find("caption")
    caption = caption_el.get_text(" ", strip=True) if caption_el else ""

    rows: list[list[str]] = []
    for tr in table.find_all("tr"):
        cells = tr.find_all(["th", "td"], recursive=False)
        if not cells:
            cells = tr.find_all(["th", "td"])
        if not cells:
            continue
        row = [_WS_RE.sub(" ", c.get_text(" ", strip=True)).replace("|", "\\|") for c in cells]
        if any(cell for cell in row):
            rows.append(row)

    if not rows:
        return caption, ""

    col_count = max(len(r) for r in rows)
    padded = [r + [""] * (col_count - len(r)) for r in rows]
    lines = ["| " + " | ".join(padded[0]) + " |"]
    lines.append("| " + " | ".join(["---"] * col_count) + " |")
    for row in padded[1:]:
        lines.append("| " + " | ".join(row) + " |")
    text = "\n".join(lines)
    if caption:
        text = f"{caption}\n{text}"
    return caption, text


def _extract_chart_info(element: Tag) -> tuple[str, str] | None:
    """Extract caption, labels, and available values from chart-like elements."""
    title = ""
    parts: list[str] = []

    if element.name == "figure":
        figcaption = element.find("figcaption")
        if figcaption:
            title = figcaption.get_text(" ", strip=True)
        # Skip plain figures with neither chart cues nor svg/canvas/data.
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

    # Also inspect any non-heading text caption/summary inside a chart container.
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

    # 1. Inspect HTML comments for hidden prompt-injection directives, then remove comments.
    for comment in list(soup.find_all(string=lambda s: isinstance(s, Comment))):
        hits = detect_injection_labels(str(comment))
        if hits:
            injection_found = True
            injection_notes.extend(hits)
        comment.extract()

    # 2. Remove scripts/styles/noscript before visible extraction (preserve ld+json already read).
    for tag in list(soup.find_all(["script", "style", "noscript"])):
        tag.decompose()

    # 3. Detect & remove hidden DOM elements (common prompt-injection hiding vector).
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

    # 4. Drop non-content navigation chrome (preserve <header>/<footer> if body is otherwise tiny).
    body_text_len = len(soup.get_text(" ", strip=True))
    if body_text_len > 300:
        for tag in list(soup.find_all(["nav"])):
            tag.decompose()
        for footer in list(soup.find_all("footer")):
            # Only drop footers without substantial primary info.
            if len(footer.get_text(" ", strip=True)) < 400:
                footer.decompose()

    unique_notes = list(dict.fromkeys(injection_notes))
    return injection_found, unique_notes


def _query_relevance_score(query: str, title: str, content: str) -> float:
    q_tokens = {t.lower() for t in _TOKEN_RE.findall(query)}
    if not q_tokens:
        return 0.0
    title_tokens = {t.lower() for t in _TOKEN_RE.findall(title)}
    body_tokens = {t.lower() for t in _TOKEN_RE.findall(content[:4000])}
    title_hits = len(q_tokens & title_tokens)
    body_hits = len(q_tokens & body_tokens)
    return (title_hits * 2.5) + (body_hits * 1.0)


class StructuredContentExtractor:
    """Extracts compact, deterministic, addressable slices from HTML, PDF, and text."""

    def extract_all(self, page: FetchedPage) -> tuple[list[ExtractedSlice], list[WarningItem], SourceMetadata]:
        """Parse a fetched page into all slices, page-level warnings, and metadata."""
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

        # Plain text / JSON / Markdown fallback
        text = page.body.decode(page.encoding or "utf-8", errors="replace").strip()
        doc_date = extract_iso_date(page.last_modified) or extract_iso_date(text[:1000])
        slices = self._extract_plain_text(text, doc_date)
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
            import fitz  # PyMuPDF (optional)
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
        title: str | None = None
        doc_date: str | None = extract_iso_date(page.last_modified)

        try:
            doc = fitz.open(stream=page.body, filetype="pdf")
            try:
                pdf_meta = doc.metadata or {}
                title = (pdf_meta.get("title") or "").strip() or None
                doc_date = extract_iso_date(pdf_meta.get("creationDate")) or extract_iso_date(pdf_meta.get("modDate")) or doc_date

                for page_idx in range(min(len(doc), 100)):
                    pdf_page = doc[page_idx]
                    page_text = _WS_RE.sub(" ", pdf_page.get_text("text") or "").strip()
                    if not page_text:
                        continue
                    slice_id = _make_unique_slice_id(f"page-{page_idx + 1}", used_ids)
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
                if len(doc) > 100:
                    warnings.append(
                        WarningItem(code="partial", detail=f"PDF has {len(doc)} pages; indexed first 100.")
                    )
            finally:
                doc.close()
        except Exception as exc:
            warnings.append(WarningItem(code="partial", detail=f"Could not parse PDF: {type(exc).__name__}"))

        return slices, warnings, doc_date, title

    def _extract_html(self, page: FetchedPage) -> tuple[list[ExtractedSlice], list[WarningItem], str | None, str | None]:
        charset = page.encoding or "utf-8"
        if "charset=" in (page.content_type or ""):
            charset = page.content_type.split("charset=", 1)[1].split(";", 1)[0].strip().strip('"') or "utf-8"
        try:
            html = page.body.decode(charset, errors="replace")
        except LookupError:
            html = page.body.decode("utf-8", errors="replace")

        soup = BeautifulSoup(html, "html.parser")
        doc_date = _extract_meta_date(soup, page.last_modified)

        title_el = soup.find("title")
        og_title = soup.find("meta", attrs={"property": "og:title"})
        page_title = (
            (title_el.get_text(" ", strip=True) if title_el else "")
            or (str(og_title.get("content", "")).strip() if og_title else "")
        ) or None

        warnings: list[WarningItem] = []

        # Pagination detection before removing <nav>
        has_pagination = bool(
            soup.find("link", attrs={"rel": lambda v: v and "next" in ([v] if isinstance(v, str) else v)})
            or soup.find("a", attrs={"rel": lambda v: v and "next" in ([v] if isinstance(v, str) else v)})
            or soup.select_one(".pagination, [aria-label*='pagination' i], [aria-label*='pages' i]")
        )
        if has_pagination:
            warnings.append(
                WarningItem(
                    code="partial",
                    detail="Pagination controls detected; additional pages may contain more content.",
                )
            )

        hidden_injection, injection_labels = _strip_hidden_and_boilerplate(soup)
        if hidden_injection:
            warnings.append(
                WarningItem(
                    code="injection",
                    detail=(
                        "Hidden HTML content or comment directives stripped ("
                        + ", ".join(injection_labels[:4])
                        + ")."
                    )[:300],
                )
            )

        root = soup.find("main") or soup.find("article") or soup.find(attrs={"role": "main"}) or soup.body or soup
        slices: list[ExtractedSlice] = []
        used_ids: set[str] = set()

        # Walk top-level structured elements inside `root` in document order.
        heading_stack: list[tuple[int, str]] = []
        current_title = page_title or "Overview"
        current_id_hint = "overview"
        current_lines: list[str] = []
        extracted_element_ids: set[int] = set()

        def flush_section() -> None:
            text = "\n".join(line for line in current_lines if line).strip()
            if not text:
                return
            sid = _make_unique_slice_id(current_id_hint or current_title, used_ids, text[:32])
            slices.append(
                ExtractedSlice(
                    slice_id=sid,
                    kind="section",
                    title=current_title[:200],
                    content=text,
                    tokens=estimate_tokens(text),
                    date=extract_iso_date(text) or doc_date,
                )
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
                extracted_element_ids.add(id(el))
                continue

            if el.name == "table":
                caption, md = _table_to_markdown(el)
                if md:
                    extracted_element_ids.add(id(el))
                    table_title = caption or f"{current_title} (Table)"
                    id_hint = str(el.get("id", "")).strip() or f"table-{table_title}"
                    sid = _make_unique_slice_id(id_hint, used_ids, md[:32])
                    slices.append(
                        ExtractedSlice(
                            slice_id=sid,
                            kind="table",
                            title=table_title[:200],
                            content=md,
                            tokens=estimate_tokens(md),
                            date=doc_date,
                        )
                    )
                continue

            if (
                el.name in {"figure", "canvas", "svg"}
                or el.has_attr("data-chart")
                or "chart" in " ".join(el.get("class", [])).lower()
            ):
                # Skip tiny decorative SVGs with no title/desc/text.
                if el.name == "svg" and not (el.find("title") or el.find("desc") or el.find("text") or el.get("aria-label")):
                    continue
                chart = _extract_chart_info(el)
                if chart is not None:
                    extracted_element_ids.add(id(el))
                    chart_title, chart_content = chart
                    id_hint = str(el.get("id", "")).strip() or f"chart-{chart_title}"
                    sid = _make_unique_slice_id(id_hint, used_ids, chart_content[:32])
                    slices.append(
                        ExtractedSlice(
                            slice_id=sid,
                            kind="chart",
                            title=chart_title[:200],
                            content=chart_content,
                            tokens=estimate_tokens(chart_content),
                            date=doc_date,
                        )
                    )
                continue

            if el.name in {"p", "li", "blockquote", "pre"}:
                text = _WS_RE.sub(" ", el.get_text(" ", strip=True)).strip()
                if text:
                    current_lines.append(text)
                    extracted_element_ids.add(id(el))

        flush_section()

        # Fallback if HTML had visible text only inside generic <div>/<span> nodes.
        if not slices:
            fallback_text = _WS_RE.sub(" ", root.get_text(" ", strip=True)).strip()
            if fallback_text:
                sid = _make_unique_slice_id(page_title or "content", used_ids)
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

        # Also check visible text for explicit injection directives (report once).
        if not hidden_injection:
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

    def _extract_plain_text(self, text: str, doc_date: str | None) -> list[ExtractedSlice]:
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
            sid = _make_unique_slice_id(f"section-{chunk_idx}", used_ids)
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

    def build_outline(self, page: FetchedPage, query: str) -> PageOutline:
        slices, warnings, meta = self.extract_all(page)
        ranked = sorted(
            enumerate(slices),
            key=lambda pair: (-_query_relevance_score(query, pair[1].title, pair[1].content), pair[0]),
        )
        summaries = [
            SliceSummary(
                slice_id=s.slice_id,
                kind=s.kind,
                title=s.title,
                tokens=s.tokens,
            )
            for _, s in ranked[:200]
        ]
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
