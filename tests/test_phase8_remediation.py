"""Phase 8 generalizable remediation tests using strictly unrelated synthetic fixtures."""

from __future__ import annotations

import asyncio
from datetime import date

import httpx

from app.core.content_extractor import StructuredContentExtractor
from app.core.evidence_verifier import DefaultEvidenceVerifier
from app.core.query_processor import SmartQueryProcessor
from app.core.ranking_engine import BM25RankingEngine
from app.core.search_engine import CandidateDocument, CompositeSearchEngine
from app.core.spam_detector import SpamDetector
from app.core.trust_scorer import TrustScorer
from app.core.webpage_fetcher import FetchedPage
from app.utils.limits import json_byte_size
from app.utils.safe_http import SafeHttpClient


def test_legal_verifier_prefers_holding_over_party_argument_and_flags_negative() -> None:
    opinion_text = (
        "Appellant argues that the municipal transit code grants a statutory right to retroactive fare refunds. "
        "We hold that section 14(b) does not grant a statutory right to retroactive fare refunds after 30 days. "
        "Morales v. Harbor Transit Authority, 412 F.4th 208 (9th Cir. 2025)."
    )
    verifier = DefaultEvidenceVerifier()
    res = verifier.verify(
        "https://courts.example.gov/opinions/morales-2025",
        opinion_text,
        query="statutory right retroactive fare refunds",
    )
    assert res.status == "supported"
    assert res.supporting_quotes
    assert res.supporting_quotes[0].startswith("We hold that section 14(b)")
    assert "limiting/negative holding" in res.summary.lower()
    assert res.supporting_quotes[0] in opinion_text


def test_legal_holding_heading_outranks_background_section() -> None:
    html = b"""
    <html><body><main>
      <h1>Background Facts</h1>
      <p>The commuter applied for a retroactive fare refund in April 2024 following a tariff update.</p>
      <h2>Holding and Disposition</h2>
      <p>We hold that section 14(b) does not grant a statutory right to retroactive fare refunds after 30 days. Morales v. Harbor Transit Authority, 412 F.4th 208.</p>
      <h2>Related Cases</h2>
      <p>See also older tariff disputes and archival docket listings.</p>
    </main></body></html>
    """
    page = FetchedPage(
        url="https://courts.example.gov/opinions/morales",
        final_url="https://courts.example.gov/opinions/morales",
        status_code=200,
        content_type="text/html",
        body=html,
    )
    extractor = StructuredContentExtractor()
    outline = extractor.build_outline(page, "what is the holding on retroactive fare refunds?")
    assert outline.outline if hasattr(outline, "outline") else outline.slices
    slices = outline.slices
    assert "holding" in slices[0].title.lower()
    assert "related" not in slices[0].title.lower()


def test_recall_notice_provenance_and_product_isolation() -> None:
    html = b"""
    <html><body><main>
      <section class="official-notice">
        <h2>Safety Recall Notice: Cedar Ridge Ceramic Kettle</h2>
        <p>Lot CR-4402 (units 100-450) recalled on 2026-10-12 due to handle thermal crack risk. Remedy: free replacement.</p>
      </section>
      <section class="reviews">
        <h2>Customer Reviews</h2>
        <p>I heard someone say Northport Toaster lot NT-9910 was recalled too, maybe avoid it!</p>
      </section>
    </main></body></html>
    """
    page = FetchedPage(
        url="https://safety.example.gov/recalls/cedar-ridge",
        final_url="https://safety.example.gov/recalls/cedar-ridge",
        status_code=200,
        content_type="text/html",
        body=html,
    )
    extractor = StructuredContentExtractor()
    outline = extractor.build_outline(page, "Cedar Ridge Ceramic Kettle lot CR-4402 recall")
    top = outline.slices[0]
    assert "cedar ridge" in top.title.lower()
    opened = extractor.extract_slice(page, top.slice_id)
    assert opened is not None
    assert "CR-4402" in opened.content
    assert "NT-9910" not in opened.content
    assert "thermal crack" in opened.content


def test_empirical_benchmark_beats_listicle_and_unsubstantiated_hype() -> None:
    proc = SmartQueryProcessor()
    eng = BM25RankingEngine(reference_date=date(2026, 12, 26))
    trust = TrustScorer()
    spam = SpamDetector()

    real_bench = CandidateDocument(
        url="https://eng-notes.example.org/2026/embedded-olap-test",
        title="Measuring three embedded analytics engines on 1M rows",
        snippet="I ran 10000 queries/day on 2 vCPU / 4 GB hardware; p99 latency 14 ms, throughput 420 req/s.",
        published_date="2026-11-10",
    )
    prose_bench = CandidateDocument(
        url="https://systems.example.com/posts/olap-eval",
        title="Production evaluation of embedded analytics engines",
        snippet="In our workload of 500k events, memory peaked at 612 MB with 38 ms median query time.",
        published_date="2026-11-01",
    )
    seo_listicle = CandidateDocument(
        url="https://toolpicks.example.net/best-analytics-engines",
        title="Top 10 Best Embedded Analytics Engines Ranked in 2026",
        snippet="Compared by experts: pros and cons, alternatives to every analytics engine in our ultimate guide.",
        published_date="2026-12-01",
    )
    hype_article = CandidateDocument(
        url="https://hypeblog.example.net/turbo-db",
        title="This Engine Is 1000x Faster With Zero Latency Guaranteed!",
        snippet="Our benchmark proves incredible performance and infinite scale for analytics workloads.",
        published_date="2026-12-05",
    )

    assert "unsubstantiated_metrics" in spam.assess(
        url=hype_article.url, title=hype_article.title, snippet=hype_article.snippet
    ).signals
    assert trust.score(url=real_bench.url, title=real_bench.title, snippet=real_bench.snippet).score > trust.score(
        url=hype_article.url, title=hype_article.title, snippet=hype_article.snippet
    ).score

    ranked = eng.rank(
        proc.process("embedded analytics engine real measured test"),
        [seo_listicle, hype_article, prose_bench, real_bench],
        limit=4,
    )
    assert ranked[0].url in {real_bench.url, prose_bench.url}
    assert ranked[-1].url in {seo_listicle.url, hype_article.url}


def test_role_interleaving_prevents_base_results_starving_role_candidates() -> None:
    class _StubProvider:
        name = "stub"

        async def search(self, query: str, *, limit: int, account=None):  # type: ignore[no-untyped-def]
            if "security" in query.lower() or "isolation" in query.lower():
                return [
                    CandidateDocument(
                        url=f"https://sec.example.org/doc-{i}",
                        title=f"Inverter Security Isolation Spec {i}",
                        snippet="Sandbox firmware updates and vulnerability patch compliance.",
                    )
                    for i in range(limit)
                ]
            return [
                CandidateDocument(
                    url=f"https://gen.example.org/base-{i}",
                    title=f"Solar Microgrid Inverter Overview {i}",
                    snippet="General introduction to solar microgrid inverters.",
                )
                for i in range(limit)
            ]

    http = SafeHttpClient(resolve_dns=False, transport=httpx.MockTransport(lambda _r: httpx.Response(200)))
    engine = CompositeSearchEngine(
        http_client=http,
        fallback_providers=[_StubProvider()],
        max_candidates=10,
        enable_role_secondary_search=True,
    )
    pq = SmartQueryProcessor().process("solar microgrid inverter", role="security")
    items = asyncio.run(engine.search(pq, limit=10))
    assert len(items) == 10
    sec_count = sum(1 for c in items if "sec.example.org" in c.url)
    gen_count = sum(1 for c in items if "gen.example.org" in c.url)
    assert sec_count >= 4 and gen_count >= 4


def test_official_docs_table_selection_and_token_efficiency() -> None:
    nav_noise = "".join(f"<p>Boilerplate nav link item number {i} unrelated footer text.</p>" for i in range(60))
    html = (
        f"""
        <html><head><title>AuroraDB v4.2 Documentation</title></head><body>
          <nav>{nav_noise}</nav>
          <main>
            <h1>AuroraDB v4.2 Overview</h1>
            <p>Introduction to distributed document storage.</p>
            <h2>Plan Pricing</h2>
            <table id="pricing">
              <caption>Monthly Plan Pricing</caption>
              <tr><th>Plan</th><th>Minimum</th><th>Overage</th></tr>
              <tr><td>Pro</td><td>$25/mo</td><td>$0.40 per 1M ops</td></tr>
            </table>
            <h2>Execution Limits</h2>
            <table id="limits">
              <caption>Runtime Execution Limits</caption>
              <tr><th>Resource</th><th>Limit</th></tr>
              <tr><td>Memory</td><td>512 MB</td></tr>
              <tr><td>CPU</td><td>120 ms</td></tr>
            </table>
            <h2>Related Articles</h2>
            <p>See unrelated blog posts and community roundups.</p>
          </main>
        </body></html>
        """
    ).encode("utf-8")

    page = FetchedPage(
        url="https://docs.auroradb.example.com/v4.2/limits",
        final_url="https://docs.auroradb.example.com/v4.2/limits",
        status_code=200,
        content_type="text/html",
        body=html,
    )
    extractor = StructuredContentExtractor()
    outline = extractor.build_outline(page, "AuroraDB execution limits memory CPU table")
    assert outline.slices[0].kind == "table"
    assert "limits" in outline.slices[0].title.lower()

    opened = extractor.extract_slice(page, outline.slices[0].slice_id)
    assert opened is not None
    assert "512 MB" in opened.content and "120 ms" in opened.content
    assert "Boilerplate nav link" not in opened.content
    # Compact slice stays far smaller than full HTML while keeping exact table header + rows.
    assert json_byte_size({"content": opened.content}) < len(html) // 3


def test_query_processor_extracts_iso_timestamp_date() -> None:
    pq = SmartQueryProcessor().process("effective rules as of 2026-11-10T09:00:00Z")
    assert "2026-11-10" in pq.dates_mentioned
