"""Phase 10B.4: Legal-holding /inspect ranking, borderless PDF tables, and long-PDF slicing tests.

All fixtures below are SYNTHETIC and use strictly unrelated names, cases, and numbers.
PDF tests skip cleanly when optional `pymupdf` is not installed.
"""

from __future__ import annotations

import pytest

from app.core.content_extractor import _HARD_MAX_SLICE_CHARS, StructuredContentExtractor
from app.core.evidence_verifier import DefaultEvidenceVerifier
from app.core.webpage_fetcher import FetchedPage


def _html_page(body: str, url: str = "https://courts.example.gov/opinions/sample") -> FetchedPage:
    raw = f"<!doctype html><html><head><title>Sample</title></head><body><main>{body}</main></body></html>".encode("utf-8")
    return FetchedPage(url=url, final_url=url, status_code=200, content_type="text/html; charset=utf-8", body=raw)


def _pdf_page(pdf_bytes: bytes, url: str = "https://reports.example.org/doc.pdf") -> FetchedPage:
    return FetchedPage(url=url, final_url=url, status_code=200, content_type="application/pdf", body=pdf_bytes)


# ---------------------------------------------------------------------------
# Workstream A — Legal holding & evidence-aware /inspect ranking (SYNTHETIC)
# ---------------------------------------------------------------------------

def test_legal_affirmative_holding_beats_party_argument_headnote_and_facts() -> None:
    page = _html_page(
        """
        <h1>Ortega v. Valley Water District, 488 F.4th 112 (9th Cir. 2025)</h1>
        <h2>Headnote</h2>
        <p>Case summary: municipal water boards always owe treble damages for notice delays.</p>
        <h2>Facts and Procedural History</h2>
        <p>In March 2024 the district delayed a shutoff notice by two business days.</p>
        <h2>Appellant's Argument</h2>
        <p>Appellant argues that the municipal code creates an automatic treble-damages right for notice delays.</p>
        <h2>Analysis</h2>
        <p>We hold that Section 9(c) grants a private right of action for injunctive relief following untimely water shutoff notices. Ortega v. Valley Water District, 488 F.4th 112.</p>
        <h2>Dissenting Opinion</h2>
        <p>I dissent because the statute omits express remedial wording for notice delays.</p>
        """
    )
    ext = StructuredContentExtractor()
    outline = ext.build_outline(page, "Ortega v. Valley Water District holding private right notice delays")
    top = outline.slices[0]
    assert "[Holding]" in top.title
    assert "headnote" not in top.title.lower()
    assert "argument" not in top.title.lower()
    assert "dissent" not in top.title.lower()
    opened = ext.extract_slice(page, top.slice_id)
    assert opened is not None and "We hold that Section 9(c)" in opened.content


def test_legal_negative_limiting_holding_buried_deep_surfaces_and_preserves_polarity() -> None:
    filler = "".join(
        f"<h2>Section {i} Procedural Note</h2><p>Routine briefing deadline extension and docket scheduling entry {i}.</p>"
        for i in range(18)
    )
    page = _html_page(
        f"""
        <h1>Keller v. Northstar Transit, 512 F.4th 90 (2d Cir. 2026)</h1>
        {filler}
        <h2>Court's Analysis</h2>
        <p>Petitioner argues that the fare ordinance establishes a constitutional right to free peak transfers.</p>
        <h2>Opinion of the Court</h2>
        <p>We hold that the fare ordinance does not grant a constitutional right to free peak transfers for non-resident commuters. Keller v. Northstar Transit, 512 F.4th 90.</p>
        """
    )
    ext = StructuredContentExtractor()
    outline = ext.build_outline(page, "Does Keller v. Northstar Transit grant a constitutional right to free peak transfers?")
    top = outline.slices[0]
    assert "[Limiting/Negative Holding]" in top.title
    opened = ext.extract_slice(page, top.slice_id)
    assert opened is not None and "does not grant a constitutional right" in opened.content

    # Evidence verifier agrees and marks limiting/negative holding as supported (not mislabeled affirmative).
    v = DefaultEvidenceVerifier().verify(
        page.url,
        opened.content,
        query="constitutional right free peak transfers",
    )
    assert v.status == "supported"
    assert "limiting/negative holding" in v.summary.lower()


def test_legal_multi_case_isolation_prefers_queried_case() -> None:
    page = _html_page(
        """
        <h1>Consolidated Appeals Digest</h1>
        <h2>First Appeal</h2>
        <p>In Vance v. Harbor Port, 301 F.4th 19, we hold that maritime berth liens expire after 60 days.</p>
        <h2>Second Appeal</h2>
        <p>In Diaz v. Metro Airport, 305 F.4th 44, we hold that tarmac delay penalties cap at $400 per passenger.</p>
        """
    )
    ext = StructuredContentExtractor()
    outline = ext.build_outline(page, "Diaz v. Metro Airport holding tarmac delay penalties")
    assert "second appeal" in outline.slices[0].title.lower()
    opened = ext.extract_slice(page, outline.slices[0].slice_id)
    assert opened is not None and "$400 per passenger" in opened.content


def test_non_legal_page_with_holding_and_court_words_gets_no_legal_tag() -> None:
    page = _html_page(
        """
        <h1>Acadia Holding Company</h1>
        <p>Our holding company operates three tennis court complexes and rents court lighting equipment.</p>
        <h2>Membership Rates</h2>
        <p>Monthly court access costs $45.</p>
        """,
        url="https://acadia.example.com/about",
    )
    ext = StructuredContentExtractor()
    outline = ext.build_outline(page, "Acadia holding company court")
    assert all("[Holding]" not in s.title and "[Limiting/Negative Holding]" not in s.title for s in outline.slices)


# ---------------------------------------------------------------------------
# Workstream B — Borderless PDF table extraction (SYNTHETIC PDFs)
# ---------------------------------------------------------------------------

def test_borderless_pdf_financial_table_and_negatives_and_missing_cell() -> None:
    pymupdf = pytest.importorskip("pymupdf")
    doc = pymupdf.open()
    pg = doc.new_page(width=612, height=792)
    pg.insert_text((50, 60), "Consolidated Operating Results")
    rows = [
        ("Metric", "FY2025", "FY2026", "Change"),
        ("Revenue", "$1,250M", "$1,410M", "+12.8%"),
        ("Operating Income", "$210M", "($45.2M)", "-121.5%"),
        ("Net Margin", "16.8%", "", "-3.2%"),
    ]
    xs = [50, 220, 340, 460]
    y = 95
    for r in rows:
        for cx, val in zip(xs, r):
            if val:
                pg.insert_text((cx, y), val)
        y += 20
    pdf_bytes = doc.tobytes()
    doc.close()

    ext = StructuredContentExtractor()
    page = _pdf_page(pdf_bytes)
    outline = ext.build_outline(page, "operating income FY2026 change table")
    tables = [s for s in outline.slices if s.kind == "table"]
    assert tables, f"Expected borderless table slice, got: {outline.slices}"
    opened = ext.extract_slice(page, tables[0].slice_id)
    assert opened is not None
    assert "($45.2M)" in opened.content
    assert "-121.5%" in opened.content
    assert "| Metric | FY2025 | FY2026 | Change |" in opened.content
    assert "| Net Margin | 16.8% |  | -3.2% |" in opened.content
    assert len(opened.content) <= _HARD_MAX_SLICE_CHARS


def test_borderless_pdf_rejects_two_column_narrative_prose() -> None:
    pymupdf = pytest.importorskip("pymupdf")
    doc = pymupdf.open()
    pg = doc.new_page(width=612, height=792)
    y = 90
    for i in range(6):
        pg.insert_text((40, y), f"Narrative left paragraph sentence describing regional transit policy number {i}.")
        pg.insert_text((320, y), f"Narrative right column commentary explaining community survey feedback item {i}.")
        y += 18
    pdf_bytes = doc.tobytes()
    doc.close()

    ext = StructuredContentExtractor()
    slices, _, _ = ext.extract_all(_pdf_page(pdf_bytes))
    assert not any(s.kind == "table" for s in slices)
    assert any(s.kind == "section" for s in slices)


def test_borderless_pdf_mixed_prose_and_table_and_multipage_table() -> None:
    pymupdf = pytest.importorskip("pymupdf")
    doc = pymupdf.open()
    xs = [50, 220, 380]

    # Page 1: prose + borderless table
    p1 = doc.new_page(width=612, height=792)
    p1.insert_text((50, 50), "Annual regional logistics summary highlighting port efficiency gains across terminals.")
    p1.insert_text((50, 95), "Terminal Throughput")
    rows1 = [("Terminal", "Volume", "Share"), ("Alpha", "120k", "40%"), ("Beta", "90k", "30%"), ("Gamma", "60k", "20%")]
    y = 120
    for r in rows1:
        for cx, val in zip(xs, r):
            p1.insert_text((cx, y), val)
        y += 18

    # Page 2: continuation of same table header
    p2 = doc.new_page(width=612, height=792)
    rows2 = [("Terminal", "Volume", "Share"), ("Delta", "30k", "10%"), ("Epsilon", "15k", "5%"), ("Zeta", "10k", "3%")]
    y = 100
    for r in rows2:
        for cx, val in zip(xs, r):
            p2.insert_text((cx, y), val)
        y += 18

    pdf_bytes = doc.tobytes()
    doc.close()

    ext = StructuredContentExtractor()
    slices, _, _ = ext.extract_all(_pdf_page(pdf_bytes))
    tbls = [s for s in slices if s.kind == "table"]
    assert len(tbls) >= 2
    assert any("Page 1 Table" in t.title for t in tbls)
    assert any("cont. from p. 1" in t.title for t in tbls)


# ---------------------------------------------------------------------------
# Workstream C — Long PDFs (>105 pages), limits, warnings, sub-page slicing
# ---------------------------------------------------------------------------

def test_long_pdf_120_pages_finds_content_past_old_100_page_cap() -> None:
    pymupdf = pytest.importorskip("pymupdf")
    doc = pymupdf.open()
    for i in range(1, 121):
        pg = doc.new_page()
        pg.insert_text((50, 40), "RUNNING CORPORATE HEADER")
        if i == 112:
            pg.insert_text((50, 120), "Unique buried disclosure: cobalt reserve estimate is 48,500 metric tons.")
        else:
            pg.insert_text((50, 120), f"Routine archival filing entry for fiscal period sequence {i}.")
        pg.insert_text((50, 760), f"Page {i} of 120")
    pdf_bytes = doc.tobytes()
    doc.close()

    ext = StructuredContentExtractor()
    page = _pdf_page(pdf_bytes)
    outline = ext.build_outline(page, "cobalt reserve estimate 48500 metric tons")
    assert outline.slices[0].title.startswith("Page 112")
    opened = ext.extract_slice(page, outline.slices[0].slice_id)
    assert opened is not None
    assert "48,500 metric tons" in opened.content
    assert "RUNNING CORPORATE HEADER" not in opened.content
    assert not any("page limit reached" in w.detail.lower() for w in outline.warnings)


def test_long_pdf_respects_page_and_char_limits_with_clear_warnings() -> None:
    pymupdf = pytest.importorskip("pymupdf")
    doc = pymupdf.open()
    for i in range(25):
        pg = doc.new_page()
        y = 72
        for line_i in range(6):
            pg.insert_text((50, y), f"Detailed compliance record page {i + 1} clause {line_i + 1}: regulatory fee terms.")
            y += 18
    pdf_bytes = doc.tobytes()
    doc.close()

    # Page limit hit
    ext_pages = StructuredContentExtractor(pdf_max_pages=10)
    slices_p, warns_p, _ = ext_pages.extract_all(_pdf_page(pdf_bytes))
    assert len(slices_p) <= 10
    assert any(w.code == "partial" and "page limit" in w.detail.lower() for w in warns_p)

    # Char limit hit
    ext_chars = StructuredContentExtractor(pdf_max_pages=100, pdf_max_chars=4500)
    slices_c, warns_c, _ = ext_chars.extract_all(_pdf_page(pdf_bytes))
    assert len(slices_c) < 25
    assert any(w.code == "partial" and "character limit" in w.detail.lower() for w in warns_c)

    # All slices respect 4,000-char hard cap
    assert all(len(s.content) <= _HARD_MAX_SLICE_CHARS for s in slices_p + slices_c)


def test_pdf_subpage_hard_chunking_keeps_all_text_under_4000_chars() -> None:
    pymupdf = pytest.importorskip("pymupdf")
    doc = pymupdf.open()
    pg = doc.new_page(width=612, height=1600)
    y = 40
    for i in range(90):
        pg.insert_text((40, y), f"Line {i + 1}: regional regulatory disclosure clause covering metric {i + 100} and fee schedule.")
        y += 16
    pdf_bytes = doc.tobytes()
    doc.close()

    ext = StructuredContentExtractor()
    slices, _, _ = ext.extract_all(_pdf_page(pdf_bytes))
    assert len(slices) >= 2
    assert all(len(s.content) <= _HARD_MAX_SLICE_CHARS for s in slices)
    assert all("Page 1" in s.title for s in slices)
