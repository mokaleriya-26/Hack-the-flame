"""Phase 9C: Real PyMuPDF PDF extraction verification tests.

Automatically skipped if the optional `pymupdf` package is not installed.
"""

from __future__ import annotations

import pytest

pymupdf = pytest.importorskip("pymupdf")

from app.core.content_extractor import StructuredContentExtractor
from app.core.webpage_fetcher import FetchedPage


def _make_pdf_page(pdf_bytes: bytes, url: str = "https://docs.example.org/report.pdf") -> FetchedPage:
    return FetchedPage(
        url=url,
        final_url=url,
        status_code=200,
        content_type="application/pdf",
        body=pdf_bytes,
    )


def test_real_pdf_normal_text_and_metadata_date() -> None:
    doc = pymupdf.open()
    doc.set_metadata({"title": "Harbor Transit Fare Schedule", "creationDate": "D:20261110090000Z"})
    pg = doc.new_page()
    pg.insert_text((72, 72), "Harbor Transit monthly pass costs $85 starting 2026-12-01.")
    pg.insert_text((72, 96), "Seniors receive a 50% discount on all off-peak ferries.")
    pdf_bytes = doc.tobytes()
    doc.close()

    ext = StructuredContentExtractor()
    slices, warnings, meta = ext.extract_all(_make_pdf_page(pdf_bytes))
    assert meta.title == "Harbor Transit Fare Schedule"
    assert meta.published_date == "2026-11-10"
    assert len(slices) == 1
    assert "$85" in slices[0].content
    assert "50%" in slices[0].content
    assert not any(w.code == "login_required" for w in warnings)


def test_real_pdf_multicolumn_reading_order() -> None:
    doc = pymupdf.open()
    pg = doc.new_page(width=612, height=792)
    pg.insert_text((50, 60), "Full Width Annual Report Title")
    pg.insert_text((50, 110), "Left column line one alpha.")
    pg.insert_text((50, 130), "Left column line two beta.")
    pg.insert_text((330, 110), "Right column line one gamma.")
    pg.insert_text((330, 130), "Right column line two delta.")
    pdf_bytes = doc.tobytes()
    doc.close()

    ext = StructuredContentExtractor()
    slices, _, _ = ext.extract_all(_make_pdf_page(pdf_bytes))
    text = slices[0].content
    assert text.index("Full Width") < text.index("Left column line one")
    assert text.index("Left column line two") < text.index("Right column line one")
    assert text.index("Right column line one") < text.index("Right column line two")


def test_real_pdf_table_extraction_preserves_columns_and_open_returns_only_table() -> None:
    doc = pymupdf.open()
    pg1 = doc.new_page(width=612, height=792)
    pg1.insert_text((50, 72), "Executive summary introducing regional freight volume across four terminals.")
    pg1.insert_text((50, 96), "See page 2 for the complete quarterly fee schedule table.")

    pg2 = doc.new_page(width=612, height=792)
    pg2.insert_text((50, 50), "Quarterly Freight Tariff Table")
    # Draw an explicit bordered 3x3 table so PyMuPDF find_tables() detects cell boundaries reliably.
    x_edges = [50, 210, 360, 510]
    y_edges = [80, 110, 140, 170]
    shape = pg2.new_shape()
    for y in y_edges:
        shape.draw_line((x_edges[0], y), (x_edges[-1], y))
    for x in x_edges:
        shape.draw_line((x, y_edges[0]), (x, y_edges[-1]))
    shape.finish(color=(0, 0, 0), width=1)
    shape.commit()

    rows = [
        ["Service", "Rate", "Surcharge"],
        ["Standard", "$140/ton", "4.5%"],
        ["Express", "$290/ton", ""],
    ]
    for r_idx, row in enumerate(rows):
        for c_idx, val in enumerate(row):
            if val:
                pg2.insert_text((x_edges[c_idx] + 8, y_edges[r_idx] + 20), val)

    pdf_bytes = doc.tobytes()
    doc.close()

    ext = StructuredContentExtractor()
    page = _make_pdf_page(pdf_bytes)
    outline = ext.build_outline(page, "quarterly freight tariff rate surcharge table")
    assert outline.slices[0].kind == "table"

    opened = ext.extract_slice(page, outline.slices[0].slice_id)
    assert opened is not None
    assert opened.kind == "table"
    assert "| Service | Rate | Surcharge |" in opened.content
    assert "| Standard | $140/ton | 4.5% |" in opened.content
    assert "| Express | $290/ton |  |" in opened.content
    # Only the requested table slice is returned, not page 1 prose.
    assert "Executive summary" not in opened.content


def test_real_pdf_strips_repeated_running_headers_and_page_numbers() -> None:
    doc = pymupdf.open()
    for i in range(4):
        pg = doc.new_page()
        pg.insert_text((72, 40), "CONFIDENTIAL MUNICIPAL DRAFT")
        pg.insert_text((72, 120), f"Unique substantive content paragraph for section {i + 1}.")
        pg.insert_text((72, 760), f"Page {i + 1} of 4")
    pdf_bytes = doc.tobytes()
    doc.close()

    ext = StructuredContentExtractor()
    slices, _, _ = ext.extract_all(_make_pdf_page(pdf_bytes))
    assert len(slices) == 4
    for s in slices:
        assert "CONFIDENTIAL MUNICIPAL DRAFT" not in s.content
        assert "Unique substantive content" in s.content


def test_real_pdf_malformed_empty_scanned_encrypted_and_large() -> None:
    ext = StructuredContentExtractor()

    # Malformed bytes
    slices, warns, _ = ext.extract_all(_make_pdf_page(b"%PDF-1.7\ngarbage-corrupt-data"))
    assert slices == []
    assert any(w.code == "partial" for w in warns)

    # Empty PDF page
    doc = pymupdf.open()
    doc.new_page()
    empty_bytes = doc.tobytes()
    doc.close()
    slices, warns, _ = ext.extract_all(_make_pdf_page(empty_bytes))
    assert slices == []
    assert any("no extractable text" in w.detail.lower() for w in warns)

    # Image-only / scanned page (honestly warns OCR is not implemented)
    doc = pymupdf.open()
    pg = doc.new_page()
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 20, 20), 0)
    pix.clear_with(200)
    pg.insert_image(pymupdf.Rect(50, 50, 200, 200), pixmap=pix)
    scanned_bytes = doc.tobytes()
    doc.close()
    slices, warns, _ = ext.extract_all(_make_pdf_page(scanned_bytes))
    assert slices == []
    assert any("ocr is not implemented" in w.detail.lower() for w in warns)

    # Encrypted PDF
    doc = pymupdf.open()
    pg = doc.new_page()
    pg.insert_text((72, 72), "Protected financial filing")
    enc_bytes = doc.tobytes(encryption=pymupdf.PDF_ENCRYPT_AES_256, owner_pw="own", user_pw="usr")
    doc.close()
    slices, warns, _ = ext.extract_all(_make_pdf_page(enc_bytes))
    assert slices == []
    assert any(w.code == "login_required" for w in warns)

    # Large PDF (>100 pages -> caps cleanly at 100 and emits partial warning)
    doc = pymupdf.open()
    for i in range(105):
        pg = doc.new_page()
        pg.insert_text((72, 72), f"Entry line {i + 1}")
    large_bytes = doc.tobytes()
    doc.close()
    slices, warns, _ = ext.extract_all(_make_pdf_page(large_bytes))
    assert len(slices) == 100
    assert any("105 pages" in w.detail for w in warns)
