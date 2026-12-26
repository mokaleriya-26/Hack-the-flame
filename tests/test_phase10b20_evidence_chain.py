"""Phase 10B.20 focused regression tests for evidence chain reliability & retrieval precision."""

from __future__ import annotations

from app.core.content_extractor import StructuredContentExtractor
from app.core.evidence_verifier import DefaultEvidenceVerifier
from app.core.query_planner import LightweightQueryPlanner, is_subquery_covered
from app.core.query_processor import SmartQueryProcessor
from app.core.search_engine import CandidateDocument
from app.core.webpage_fetcher import FetchedPage


def test_subquery_coverage_handles_identifier_with_inflected_predicate() -> None:
    qp = SmartQueryProcessor()
    planner = LightweightQueryPlanner()
    plan = planner.plan(qp.process("Compare CVE-2024-3094 and CVE-2024-21626 severity and affected versions"))
    assert plan.is_multi_hop is True
    assert len(plan.subqueries) == 2

    only_3094 = [
        CandidateDocument(
            url="https://nvd.nist.gov/vuln/detail/CVE-2024-3094",
            title="CVE-2024-3094 Detail",
            snippet="Critical vulnerability severity 10.0 affecting XZ Utils 5.6.0 and 5.6.1.",
        )
    ]
    assert is_subquery_covered(plan.subqueries[0], only_3094) is True
    # Must NEVER mark the second CVE as covered by the first CVE's page.
    assert is_subquery_covered(plan.subqueries[1], only_3094) is False


def test_duplicate_headings_and_large_table_exact_slice_retrieval() -> None:
    extractor = StructuredContentExtractor()
    html = """<html><body>
    <section><h2>Overview</h2><p>First overview about pricing $10 per month.</p></section>
    <section><h2>Overview</h2><p>Second overview about security isolation sandbox.</p></section>
    </body></html>"""
    page = FetchedPage(
        url="https://example.com/dup",
        final_url="https://example.com/dup",
        status_code=200,
        content_type="text/html",
        body=html.encode("utf-8"),
    )
    slices, _, _ = extractor.extract_all(page)
    ids = [s.slice_id for s in slices]
    assert len(ids) == len(set(ids)) == 2
    first = extractor.extract_slice(page, ids[0])
    second = extractor.extract_slice(page, ids[1])
    assert first is not None and "pricing $10" in first.content
    assert second is not None and "security isolation sandbox" in second.content

    rows = "".join(f"<tr><td>Item {i}</td><td>{i * 10}</td><td>Region {i % 4}</td></tr>" for i in range(1, 80))
    big_html = f"<html><body><h2>Inventory</h2><table><tr><th>Item</th><th>Count</th><th>Region</th></tr>{rows}</table></body></html>"
    big_page = FetchedPage(
        url="https://example.com/inv",
        final_url="https://example.com/inv",
        status_code=200,
        content_type="text/html",
        body=big_html.encode("utf-8"),
    )
    outline = extractor.build_outline(big_page, "Item 55 Count Region")
    assert outline.slices
    top = outline.slices[0]
    opened = extractor.extract_slice(big_page, top.slice_id)
    assert opened is not None and "Item 55" in opened.content
    assert top.tokens < 300


def test_legal_negative_holding_and_role_intents_preserved() -> None:
    ev = DefaultEvidenceVerifier()
    doc = "The court held that the statute does not grant a private right of action to individual plaintiffs."
    res = ev.verify(
        url="https://court.gov/op/1",
        content=doc,
        query="Does the statute grant a private right of action to individual plaintiffs?",
    )
    assert res.status == "supported"
    assert "[limiting/negative holding]" in res.summary

    qp = SmartQueryProcessor()
    roles = {r: set(qp.process("Acme Corp 2024 Form 10-K revenue and risk", role=r).expanded_terms) for r in ("engineering", "security", "finance", "legal")}
    assert roles["engineering"] != roles["security"]
    assert roles["finance"] != roles["legal"]
    assert "cve" in roles["security"]
    assert "holding" in roles["legal"]
