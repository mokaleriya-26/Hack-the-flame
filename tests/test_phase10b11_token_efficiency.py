"""Phase 10B.11: Deterministic regression tests for token-minimal outlines, review-card
capping, duplicate-slice suppression, exact-year/version/statement selection, top-5
Exa quality escalation, and official notice spam exemption.
"""

from __future__ import annotations

import asyncio
from datetime import date

import httpx

from app.api.schemas import SourceHint
from app.core.content_extractor import ExtractedSlice, StructuredContentExtractor
from app.core.query_processor import SmartQueryProcessor
from app.core.ranking_engine import BM25RankingEngine
from app.core.search_engine import CandidateDocument, CompositeSearchEngine
from app.core.spam_detector import SpamDetector
from app.core.trust_scorer import analyze_source_authenticity
from app.core.webpage_fetcher import FetchedPage
from app.utils.safe_http import SafeHttpClient


def test_review_card_capping_reduces_outline_tokens_and_preserves_evidence() -> None:
    reviews_html = "".join(
        f"<div class='review' id='rev-{i}'><p>Customer note {i}: great barley malt quality and packaging.</p></div>"
        for i in range(29)
    )
    html = (
        f"<html><head><title>Product Page</title></head><body>"
        f"<h1>Light Malt Extract</h1>"
        f"<p>1 lb resealable bag. See official recall notice dated 2026-11-18 for lot BW-2109.</p>"
        f"<table><caption>Product Specs</caption><tr><th>Detail</th><th>Value</th></tr>"
        f"<tr><td>Pack size</td><td>1 lb</td></tr><tr><td>Lot</td><td>BW-2109</td></tr></table>"
        f"<h2>Customer Reviews</h2>{reviews_html}"
        f"</body></html>"
    ).encode("utf-8")

    page = FetchedPage(
        url="https://shop.example.org/malt",
        final_url="https://shop.example.org/malt",
        status_code=200,
        content_type="text/html; charset=utf-8",
        body=html,
    )
    ext = StructuredContentExtractor()
    all_slices, _, _ = ext.extract_all(page)
    total_all_tokens = sum(s.tokens for s in all_slices)

    # Unqueried recall/spec question: reviews capped at <= 2 while table & notice survive!
    compact = ext.rank_slices(all_slices, "recall notice lot BW-2109 pack size", compact=True)
    compact_rev_count = sum(1 for item in compact if item.slice_id.startswith("rev-"))
    compact_tokens = sum(item.tokens for item in compact)
    assert compact_rev_count <= 2
    assert any(item.kind == "table" for item in compact)
    assert compact_tokens < total_all_tokens * 0.45

    # Explicit reviews query still surfaces up to 5 reviews.
    rev_outline = ext.rank_slices(all_slices, "customer reviews feedback packaging", compact=True)
    assert 2 < sum(1 for item in rev_outline if item.slice_id.startswith("rev-")) <= 5


def test_duplicate_slice_suppression_in_compact_outline() -> None:
    ext = StructuredContentExtractor()
    slices = [
        ExtractedSlice("s1", "section", "Primary Spec", "Memory limit is 512 MB and CPU limit is 120 ms.", 12),
        ExtractedSlice("s2", "section", "Repeated Summary", "Memory limit is 512 MB and CPU limit is 120 ms.", 12),
        ExtractedSlice("s3", "section", "Unique Note", "Timeouts default to 30 seconds on free tier.", 10),
    ]
    compact = ext.rank_slices(slices, "memory limit CPU", compact=True)
    ids = [c.slice_id for c in compact]
    assert "s1" in ids and "s3" in ids
    assert "s2" not in ids


def test_exact_year_and_financial_statement_slice_selection() -> None:
    ext = StructuredContentExtractor()

    # Olympic medal table: 1992 query MUST select 1992 table over 2008 table.
    medals = [
        ExtractedSlice("t-2008", "table", "Medals Table 2008 Beijing", "| Year | Gold | Silver |\n| --- | --- | --- |\n| 2008 | 7 | 16 |", 20, provenance="table"),
        ExtractedSlice("t-1992", "table", "Medals Table 1992 Barcelona", "| Year | Gold | Silver |\n| --- | --- | --- |\n| 1992 | 8 | 5 |", 20, provenance="table"),
    ]
    r1992 = ext.rank_slices(medals, "France medals 1992", compact=True)
    assert r1992[0].slice_id == "t-1992"

    # Financial filing: Consolidated Balance Sheets MUST beat Note 1 Accounting Policies.
    fin = [
        ExtractedSlice("note-1", "table", "Note 1 — Accounting Policies", "| Policy | Assets |\n| --- | --- |\n| Basis | Consolidated |", 18, provenance="table"),
        ExtractedSlice("bal", "table", "Consolidated Balance Sheets", "| Line | 2023 |\n| --- | --- |\n| Total assets | 411,976 |", 18, provenance="table"),
    ]
    rfin = ext.rank_slices(fin, "2023 consolidated balance sheet total assets", compact=True)
    assert rfin[0].slice_id == "bal"


def test_versioned_docs_draft_rfc_and_chronology_ranking() -> None:
    qp = SmartQueryProcessor()
    eng = BM25RankingEngine(reference_date=date(2026, 12, 26))

    # 1. PostgreSQL 18 beats ancient 8.4 and 8.2 unless older version explicitly queried.
    pg_docs = [
        CandidateDocument("https://www.postgresql.org/docs/8.2/datatype-numeric.html", "PostgreSQL 8.2 Numeric Types", "Table 8.1 numeric types storage size and range."),
        CandidateDocument("https://www.postgresql.org/docs/8.4/datatype-numeric.html", "PostgreSQL 8.4 Numeric Types", "Table 8.1 numeric types storage size and range."),
        CandidateDocument("https://www.postgresql.org/docs/18/datatype-numeric.html", "PostgreSQL 18 Numeric Types", "Table 8.1 numeric types storage size and range."),
    ]
    pg_ranked = eng.rank(qp.process("PostgreSQL numeric types storage size"), pg_docs, limit=3)
    assert pg_ranked[0].url.endswith("/18/datatype-numeric.html")
    pg_old = eng.rank(qp.process("PostgreSQL 8.4 numeric types"), pg_docs, limit=3)
    assert pg_old[0].url.endswith("/8.4/datatype-numeric.html")

    # 2. Final RFC beats draft RFC.
    rfc_docs = [
        CandidateDocument("https://datatracker.ietf.org/doc/draft-ietf-httpbis-cache/16/", "HTTP Caching draft-16", "HTTP caching freshness lifetime and validation."),
        CandidateDocument("https://www.rfc-editor.org/rfc/rfc9111.html", "RFC 9111: HTTP Caching", "HTTP caching freshness lifetime and validation."),
    ]
    rfc_ranked = eng.rank(qp.process("RFC 9111 HTTP caching freshness"), rfc_docs, limit=2)
    assert "rfc9111.html" in rfc_ranked[0].url

    # 3. Release chronology beats /blog/all index.
    go_docs = [
        CandidateDocument("https://go.dev/blog/all", "The Go Blog - Index", "Index of Go blog posts and release announcements."),
        CandidateDocument("https://go.dev/doc/devel/release", "Go Release History", "Complete chronology of Go stable feature releases."),
    ]
    go_ranked = eng.rank(qp.process("Go stable feature releases chronology"), go_docs, limit=2)
    assert go_ranked[0].url == "https://go.dev/doc/devel/release"


def test_official_notice_exempt_from_repetitive_phrases_penalty() -> None:
    det = SpamDetector()
    text = (
        "Recall notice dated 2026-11-18 for Brightwell Light Malt Extract lot BW-2109. "
        "Lot BW-2109 should not be consumed. Return lot BW-2109 for a refund. "
        "Brightwell Light Malt Extract lot BW-2109 only."
    )
    res = det.assess(url="https://brightwell.example/notices/2026-11-18", title="Recall notice lot BW-2109", snippet=text)
    assert "repetitive_phrases" not in res.signals


def test_top5_quality_gate_triggers_exa_and_preserves_direct_isolation() -> None:
    # Even with 15 clean blogs at ranks 6-20, a junk TOP 5 MUST escalate to Exa!
    calls: list[str] = []

    class _JunkTop5:
        name = "tavily"

        async def search(self, query: str, *, limit: int, account=None):
            calls.append("tavily")
            top5 = [
                CandidateDocument(f"https://legalclarity.org/post-{i}", f"Legal Summary {i}", "SEO summary.")
                for i in range(5)
            ]
            tail = [
                CandidateDocument(f"https://plainblog{i}.example.org/a", f"Plain Blog {i}", "Ordinary blog article.")
                for i in range(15)
            ]
            return top5 + tail

    class _ExaPrimary:
        name = "exa"

        async def search(self, query: str, *, limit: int, account=None):
            calls.append("exa")
            return [CandidateDocument("https://www.law.cornell.edu/supremecourt/text/372/335", "Gideon v. Wainwright", "Official court opinion.")]

    http = SafeHttpClient(resolve_dns=False, transport=httpx.MockTransport(lambda _r: httpx.Response(200, json={"results": []})))
    eng = CompositeSearchEngine(http_client=http, fallback_providers=[_JunkTop5(), _ExaPrimary()])
    items = asyncio.run(eng.search(SmartQueryProcessor().process("Gideon v. Wainwright holding")))
    assert calls == ["tavily", "exa"]
    assert any("law.cornell.edu" in c.url for c in items)

    # Authenticity checks for new primary/secondary mappings.
    assert analyze_source_authenticity("https://supreme.justia.com/cases/federal/us/372/335/").kind == "canonical_primary"
    assert analyze_source_authenticity("https://web.archive.org/web/20260309/https://djangoproject.com/download").kind == "mirror"
    assert analyze_source_authenticity("https://archive.org/stream/rfc9113/rfc9113_djvu.txt").kind == "mirror"
    assert analyze_source_authenticity("https://www.courtlistener.com/?q=%22Foo+v.+Bar%22").kind == "low_value"
    assert analyze_source_authenticity("https://huggingface.co/datasets/x/y").kind == "mirror"
    assert analyze_source_authenticity("https://www.uscourts.gov/educational-resources/x").kind == "secondary_legit"

    # Strict direct_search_url isolation stays intact!
    calls.clear()
    empty = asyncio.run(eng.search(SmartQueryProcessor().process("Gideon holding"), source=SourceHint(search_url="https://box.example/search")))
    assert empty == [] and calls == []
