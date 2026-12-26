"""Phase 10B.13 regression tests: SEC Inline XBRL table compression & financial statement ranking."""

from __future__ import annotations

from app.core.content_extractor import (
    _HARD_MAX_SLICE_CHARS,
    StructuredContentExtractor,
    _compress_table_grid,
)
from app.core.webpage_fetcher import FetchedPage


def _html_page(body_html: str, url: str = "https://www.sec.gov/Archives/edgar/data/1/filing.htm") -> FetchedPage:
    html = f"<html><head><title>Form 10-K</title></head><body>{body_html}</body></html>"
    return FetchedPage(
        url=url,
        final_url=url,
        status_code=200,
        content_type="text/html; charset=utf-8",
        body=html.encode("utf-8"),
    )


def _assert_uniform_table_pipes(markdown: str) -> None:
    lines = [ln for ln in markdown.splitlines() if ln.startswith("|")]
    assert lines, "Expected at least one markdown table row"
    pipe_counts = {ln.count("|") for ln in lines}
    assert len(pipe_counts) == 1, f"Inconsistent column alignment: {pipe_counts}\n{markdown}"


def test_inline_xbrl_operations_and_percent_change_compression() -> None:
    """3-subcolumn Inline XBRL tables compress cleanly with signs, currency, units, and % intact."""
    page = _html_page(
        """
        <p>(In millions, except per share amounts)</p>
        <table>
          <tr><td></td><td></td><td></td><td></td><td></td><td></td><td></td><td></td><td></td><td></td><td></td><td></td></tr>
          <tr><td colspan="3"></td><td colspan="3">September 26, 2026</td><td colspan="3"></td><td colspan="3">September 27, 2025</td></tr>
          <tr><td colspan="3">Net sales:</td><td colspan="3"></td><td colspan="3"></td><td colspan="3"></td></tr>
          <tr>
            <td colspan="3">Products</td>
            <td>$</td><td>355,533</td><td></td>
            <td colspan="3"></td>
            <td>$</td><td>307,003</td><td></td>
          </tr>
          <tr>
            <td colspan="3">Services</td>
            <td colspan="2">123,301</td><td></td>
            <td colspan="3"></td>
            <td colspan="2">109,158</td><td></td>
          </tr>
          <tr>
            <td colspan="3">Total net sales</td>
            <td colspan="2">478,834</td><td></td>
            <td colspan="3"></td>
            <td colspan="2">416,161</td><td></td>
          </tr>
          <tr>
            <td colspan="3">Other income/(expense), net</td>
            <td colspan="2">1,174</td><td></td>
            <td colspan="3"></td>
            <td colspan="2">( 321 )</td><td></td>
          </tr>
          <tr>
            <td colspan="3">Net income</td>
            <td>$</td><td>132,175</td><td></td>
            <td colspan="3"></td>
            <td>$</td><td>112,010</td><td></td>
          </tr>
        </table>
        <table>
          <tr><td colspan="3"></td><td colspan="3">2026</td><td colspan="3">Change</td><td colspan="3">2025</td></tr>
          <tr>
            <td colspan="3">Americas</td>
            <td>$</td><td>198,083</td><td></td>
            <td colspan="3"></td>
            <td colspan="2">11</td><td>%</td>
            <td colspan="3"></td>
            <td>$</td><td>178,353</td><td></td>
          </tr>
          <tr>
            <td colspan="3">Greater China</td>
            <td colspan="2">82,378</td><td></td>
            <td colspan="3"></td>
            <td colspan="2">(4)</td><td>%</td>
            <td colspan="3"></td>
            <td colspan="2">64,377</td><td></td>
          </tr>
          <tr>
            <td colspan="3">Total net sales</td>
            <td>$</td><td>478,834</td><td></td>
            <td colspan="3"></td>
            <td colspan="2">15</td><td>%</td>
            <td colspan="3"></td>
            <td>$</td><td>416,161</td><td></td>
          </tr>
        </table>
        """
    )
    ext = StructuredContentExtractor()
    slices, _, _ = ext.extract_all(page)
    tbls = [s for s in slices if s.kind == "table"]
    assert len(tbls) == 2

    ops_md = tbls[0].content
    _assert_uniform_table_pipes(ops_md)
    assert ops_md.count("September 26, 2026") == 1
    assert ops_md.count("September 27, 2025") == 1
    assert "$355,533" in ops_md
    assert "$307,003" in ops_md
    assert "478,834" in ops_md
    assert "416,161" in ops_md
    assert "( 321 )" in ops_md
    assert "$132,175" in ops_md
    assert "$112,010" in ops_md
    # Header/data alignment is 3 columns (label + 2 periods) -> 4 pipe delimiters per row.
    assert all(ln.count("|") == 4 for ln in ops_md.splitlines() if ln.startswith("|"))

    pct_md = tbls[1].content
    _assert_uniform_table_pipes(pct_md)
    assert "$198,083" in pct_md
    assert "11%" in pct_md
    assert "(4)%" in pct_md
    assert "15%" in pct_md
    assert "$478,834" in pct_md
    assert "$416,161" in pct_md

    # Deterministic slice IDs across repeated extractions.
    slices_2, _, _ = ext.extract_all(page)
    assert [s.slice_id for s in slices_2 if s.kind == "table"] == [t.slice_id for t in tbls]


def test_preserves_distinct_equal_numbers_sparse_columns_and_subcolumn_headers() -> None:
    """Lossless guards: equal values in a 1-row table, sparse columns, and real headers stay intact."""
    # 1. Single-row table with distinct equal numeric cells (different span_ids).
    one_row = _compress_table_grid([["Metric", "100", "100"]], [[1, 2, 3]], header_row_count=1)
    assert one_row == [["Metric", "100", "100"]]

    # 2. Unrelated sparse columns must not collapse together.
    sparse = _compress_table_grid(
        [["Item", "Left", "Right"], ["A", "", "X"], ["B", "Y", ""]],
        [[1, 2, 3], [4, 5, 6], [7, 8, 9]],
        header_row_count=1,
    )
    assert sparse == [["Item", "Left", "Right"], ["A", "", "X"], ["B", "Y", ""]]

    # 3. Currency/open-paren/close-paren folding for split negative cells (`$` | `(` | `1,234` | `)`).
    split_neg = _compress_table_grid(
        [["Item", "$", "(", "1,234", ")"]],
        [[1, 2, 3, 4, 5]],
        header_row_count=1,
    )
    assert split_neg == [["Item", "$(1,234)"]]

    # 4. Empty spacer-only table yields no rows.
    assert _compress_table_grid([["", "  ", ""]]) == []

    # 5. Real multi-subcolumn header (`colspan=2` over distinct Q1 / Q2) stays expanded.
    page = _html_page(
        """
        <table>
          <thead>
            <tr><th rowspan="2">Region</th><th colspan="2">Revenue</th></tr>
            <tr><th>Q1</th><th>Q2</th></tr>
          </thead>
          <tbody>
            <tr><td>EMEA</td><td>€12.5</td><td>€14.0</td></tr>
          </tbody>
        </table>
        """
    )
    slices, _, _ = StructuredContentExtractor().extract_all(page)
    tbl = next(s for s in slices if s.kind == "table")
    assert "| Region | Revenue | Revenue |" in tbl.content
    assert "| Region | Q1 | Q2 |" in tbl.content
    assert "€12.5" in tbl.content and "€14.0" in tbl.content


def test_chunked_xbrl_table_repeats_headers_and_respects_size_cap() -> None:
    """Large Inline XBRL table chunks cleanly with repeated headers and <= 4,000 chars per slice."""
    rows = "".join(
        f"""
        <tr>
          <td colspan="3">Operating Segment Line Item {i:02d}</td>
          <td>$</td><td>{1000 + i:,}</td><td></td>
          <td colspan="3"></td>
          <td>$</td><td>{900 + i:,}</td><td></td>
        </tr>
        """
        for i in range(45)
    )
    page = _html_page(
        f"""
        <table>
          <caption>Segment Summary (In millions)</caption>
          <thead>
            <tr><th colspan="3">Segment</th><th colspan="3">FY2026</th><th colspan="3"></th><th colspan="3">FY2025</th></tr>
          </thead>
          <tbody>{rows}</tbody>
        </table>
        """
    )
    slices, _, _ = StructuredContentExtractor().extract_all(page)
    tbls = [s for s in slices if s.kind == "table"]
    assert len(tbls) >= 2
    for t in tbls:
        assert len(t.content) <= _HARD_MAX_SLICE_CHARS
        assert "FY2026" in t.content and "FY2025" in t.content
        assert "Segment Summary (In millions)" in t.content
        _assert_uniform_table_pipes(t.content)


def test_financial_statement_ranking_demotes_toc_and_note1_but_honors_explicit_index_query() -> None:
    """TOC/Index tables rank below numeric statement tables unless query explicitly asks for index/TOC."""
    page = _html_page(
        """
        <table>
          <tr><th>Index to Consolidated Financial Statements</th><th>Page</th></tr>
          <tr><td>Consolidated Statements of Operations</td><td>29</td></tr>
          <tr><td>Consolidated Balance Sheets</td><td>31</td></tr>
          <tr><td>Consolidated Statements of Cash Flows</td><td>33</td></tr>
          <tr><td>Notes to Consolidated Financial Statements</td><td>34</td></tr>
        </table>
        <h2>Note 1 – Summary of Significant Accounting Policies</h2>
        <p>The consolidated balance sheets and statements of operations follow U.S. GAAP basis of presentation.</p>
        <table>
          <tr><th>Accounting Policy</th><th>Basis of Presentation</th></tr>
          <tr><td>Consolidated balance sheets</td><td>Historical cost and fair value disclosures</td></tr>
          <tr><td>Consolidated statements of operations</td><td>Accrual basis revenue recognition</td></tr>
        </table>
        <h2>Consolidated Statements of Operations</h2>
        <table>
          <tr><td colspan="3"></td><td colspan="3">September 26, 2026</td><td colspan="3">September 27, 2025</td></tr>
          <tr><td colspan="3">Total net sales</td><td>$</td><td>478,834</td><td></td><td>$</td><td>416,161</td><td></td></tr>
          <tr><td colspan="3">Gross margin</td><td colspan="2">233,602</td><td></td><td colspan="2">195,201</td><td></td></tr>
          <tr><td colspan="3">Operating income</td><td colspan="2">158,063</td><td></td><td colspan="2">133,050</td><td></td></tr>
          <tr><td colspan="3">Net income</td><td>$</td><td>132,175</td><td></td><td>$</td><td>112,010</td><td></td></tr>
        </table>
        <h2>Consolidated Balance Sheets</h2>
        <table>
          <tr><td colspan="3"></td><td colspan="3">September 26, 2026</td><td colspan="3">September 27, 2025</td></tr>
          <tr><td colspan="3">Total current assets</td><td>$</td><td>173,857</td><td></td><td>$</td><td>147,957</td><td></td></tr>
          <tr><td colspan="3">Total non-current assets</td><td colspan="2">230,691</td><td></td><td colspan="2">211,284</td><td></td></tr>
          <tr><td colspan="3">Total assets</td><td>$</td><td>404,548</td><td></td><td>$</td><td>359,241</td><td></td></tr>
        </table>
        <h2>Consolidated Statements of Cash Flows</h2>
        <table>
          <tr><td colspan="3"></td><td colspan="3">September 26, 2026</td><td colspan="3">September 27, 2025</td></tr>
          <tr><td colspan="3">Net income</td><td>$</td><td>132,175</td><td></td><td>$</td><td>112,010</td><td></td></tr>
          <tr><td colspan="3">Cash generated by operating activities</td><td>$</td><td>145,097</td><td></td><td>$</td><td>111,482</td><td></td></tr>
        </table>
        """
    )
    ext = StructuredContentExtractor()
    slices, _, _ = ext.extract_all(page)
    by_id = {s.slice_id: s for s in slices}

    ops_top = by_id[ext.rank_slices(slices, "consolidated statements of operations total net sales net income")[0].slice_id]
    assert ops_top.kind == "table"
    assert "Consolidated Statements of Operations" in ops_top.title
    assert "Note 1" not in ops_top.title
    assert "478,834" in ops_top.content and "132,175" in ops_top.content
    assert "Index to Consolidated Financial Statements" not in ops_top.content

    bs_top = by_id[ext.rank_slices(slices, "consolidated balance sheets total assets")[0].slice_id]
    assert bs_top.kind == "table"
    assert "Consolidated Balance Sheets" in bs_top.title
    assert "404,548" in bs_top.content and "359,241" in bs_top.content
    assert "Note 1" not in bs_top.title

    cf_top = by_id[ext.rank_slices(slices, "consolidated statements of cash flows operating activities")[0].slice_id]
    assert cf_top.kind == "table"
    assert "Consolidated Statements of Cash Flows" in cf_top.title
    assert "Note 1" not in cf_top.title
    assert "145,097" in cf_top.content and "111,482" in cf_top.content

    # Explicit index/TOC query still retrieves the index table.
    idx_top = by_id[ext.rank_slices(slices, "index to consolidated financial statements")[0].slice_id]
    assert "Index to Consolidated Financial Statements" in idx_top.content

    # Explicit accounting policies query still retrieves Note 1.
    policy_top = by_id[ext.rank_slices(slices, "note 1 summary of significant accounting policies")[0].slice_id]
    assert "Note 1" in policy_top.title


def test_banner_row_colspan_label_deduplication_and_negative_values() -> None:
    """Full-width section banner rows do not repeat their label across every period column."""
    page = _html_page(
        """
        <table>
          <tr><td colspan="3"></td><td colspan="3">2026</td><td colspan="3">2025</td></tr>
          <tr><td colspan="9">ASSETS:</td></tr>
          <tr><td colspan="3">Current assets</td><td>$</td><td>100</td><td></td><td>$</td><td>90</td><td></td></tr>
          <tr><td colspan="3">Adjustment</td><td colspan="2"></td><td></td><td colspan="2">(25)</td><td></td></tr>
        </table>
        """
    )
    slices, _, _ = StructuredContentExtractor().extract_all(page)
    tbl = next(s for s in slices if s.kind == "table")
    _assert_uniform_table_pipes(tbl.content)
    assert tbl.content.count("ASSETS:") == 1
    assert "$100" in tbl.content and "$90" in tbl.content and "(25)" in tbl.content
