"""Phase 10B.6: Reproducible ranking calibration, role profiles, and diagnostics tests.

Uses the sanitized captured Tavily fixture (`tests/fixtures/tavily_rfc9110_sanitized.json`)
plus strictly unrelated synthetic cross-domain fixtures.
"""

from __future__ import annotations

import asyncio
import json
from datetime import date
from pathlib import Path

import httpx

from app.core.query_processor import SmartQueryProcessor
from app.core.ranking_engine import BM25RankingEngine, format_ranking_diagnostics
from app.core.search_engine import CandidateDocument, CompositeSearchEngine, deduplicate_candidates
from app.core.source_comparator import ComparableSource, SourceComparator
from app.utils.safe_http import SafeHttpClient

_FIXTURE_PATH = Path(__file__).parent / "fixtures" / "tavily_rfc9110_sanitized.json"


def _load_captured_fixture() -> tuple[dict, list[CandidateDocument]]:
    data = json.loads(_FIXTURE_PATH.read_text(encoding="utf-8"))
    c_base = [CandidateDocument(**c) for c in data["raw_base"]]
    c_role = [CandidateDocument(**c) for c in data["raw_role"]]
    interleaved: list[CandidateDocument] = []
    for i in range(max(len(c_base), len(c_role))):
        if i < len(c_base):
            interleaved.append(c_base[i])
        if i < len(c_role):
            interleaved.append(c_role[i])
    return data, deduplicate_candidates(interleaved, limit=30)


def test_captured_tavily_fixture_fixes_role_hijack_and_exposes_diagnostics() -> None:
    data, deduped = _load_captured_fixture()
    pq = SmartQueryProcessor().process(data["query"], role=data["role"])
    eng = BM25RankingEngine(reference_date=date(2026, 12, 26))
    ranked = eng.rank(pq, deduped, limit=10)
    assert len(ranked) == 10
    top_urls = [r.url for r in ranked]
    # Primary RFC 9110 corpus/standard must beat the tangential RFC 10008 blog post.
    assert "9110" in ranked[0].url
    assert "https://www.rabinarayanpatra.com/blogs/http-query-method-rfc-10008" not in top_urls[:5]
    assert "https://datatracker.ietf.org/doc/html/rfc9110.html" in top_urls

    # Diagnostics helper preserves component breakdown and leaks no secrets.
    diag = format_ranking_diagnostics(pq, ranked, raw_count=len(deduped))
    assert len(diag) == 10
    assert "title_topic" in diag[0]["breakdown"]
    assert diag[0]["rank"] == 1
    assert "api_key" not in json.dumps(diag).lower()

    # Determinism across repeated runs.
    ranked_2 = eng.rank(pq, deduped, limit=10)
    assert [r.url for r in ranked_2] == top_urls
    assert [r.score for r in ranked_2] == [r.score for r in ranked]


def test_primary_standard_beats_seo_blog_and_irrelevant_authority_does_not_win() -> None:
    qp = SmartQueryProcessor()
    eng = BM25RankingEngine(reference_date=date(2026, 12, 26))

    primary = CandidateDocument(
        url="https://www.w3.org/TR/sample-spec-2026/",
        title="Sample Accessibility Standard 2026 Specification",
        snippet="Official standards specification defining keyboard focus indicators and contrast rules.",
        published_date="2026-08-01",
    )
    seo_blog = CandidateDocument(
        url="https://seotips.example.net/best-accessibility-guides",
        title="Top 10 Best Accessibility Guides Compared by Experts in 2026",
        snippet="Ultimate guide with pros and cons and alternatives to standard accessibility guides.",
        published_date="2026-10-01",
    )
    irrelevant_gov = CandidateDocument(
        url="https://agriculture.example.gov/crops/corn-yields",
        title="Annual Corn Yield Statistics",
        snippet="National agricultural production data for Midwest corn growers.",
        published_date="2026-11-01",
    )

    ranked = eng.rank(qp.process("accessibility standard specification focus indicators"), [irrelevant_gov, seo_blog, primary], limit=3)
    assert ranked[0].url == primary.url
    assert ranked[-1].url == irrelevant_gov.url


def test_government_regulation_research_paper_and_small_specialist() -> None:
    qp = SmartQueryProcessor()
    eng = BM25RankingEngine(reference_date=date(2026, 12, 26))

    gov_reg = CandidateDocument(
        url="https://safety.example.gov/regulations/boiler-pressure-402",
        title="Regulation 402: Commercial Boiler Pressure Limits",
        snippet="Official regulatory rule limiting operating pressure to 150 psi effective 2026-07-01.",
        published_date="2026-07-01",
    )
    third_party = CandidateDocument(
        url="https://quickinfo.example.net/boiler-summary",
        title="Summary of boiler rules",
        snippet="Editorial summary copied from government websites about general boiler topics.",
        published_date="2026-09-01",
    )
    ranked = eng.rank(qp.process("Regulation 402 boiler pressure limits", role="operations"), [third_party, gov_reg], limit=2)
    assert ranked[0].url == gov_reg.url

    # Small credible independent lab beats popular low-quality site; numeric ID mismatch damped.
    indie_paper = CandidateDocument(
        url="https://hydro-notes.org/papers/pump-604",
        title="Measured Efficiency of Pump Model 604",
        snippet="We tested 3 units at n=120 runs; throughput 92 req/s, p95 latency 11 ms.",
        published_date="2026-04-01",
    )
    popular_blog = CandidateDocument(
        url="https://bigsite.example.com/posts/pump-999",
        title="Pump Model 999 Overview and Architecture Limits",
        snippet="Memory, cpu, runtime, latency, benchmark buzzwords about an unrelated pump model.",
        published_date="2026-12-01",
    )
    ranked_p = eng.rank(qp.process("Pump Model 604 efficiency", role="engineering"), [popular_blog, indie_paper], limit=2)
    assert ranked_p[0].url == indie_paper.url


def test_independent_corroboration_vs_mirror_and_no_unnecessary_fallback() -> None:
    txt = "Regional rail electrification completed Phase 2 testing at 25 kV AC on 2026-09-15."
    rep = SourceComparator().compare(
        [
            ComparableSource("https://alpha.example.gov/rail", "Rail Electrification", txt, date="2026-09-15", trust=0.9),
            ComparableSource("https://copy.example.net/rail-mirror", "Rail Electrification", txt, date="2026-09-16", trust=0.5),
            ComparableSource("https://transit-univ.example.edu/study", "Independent 25 kV Rail Test", "Separate university dynamometer measurements confirmed 25 kV substation stability during peak load.", date="2026-09-20", trust=0.85),
        ]
    )
    assert rep.independent_clusters == 2
    assert "https://copy.example.net/rail-mirror" in rep.copied_urls

    # No unnecessary fallback when primary returns >= 5 unique candidates.
    calls = {"primary": 0, "fallback": 0}

    class _FullPrimary:
        name = "primary"

        async def search(self, query: str, *, limit: int, account=None):  # type: ignore[no-untyped-def]
            calls["primary"] += 1
            return [
                CandidateDocument(url=f"https://p.example.org/{i}", title=f"Doc {i}", snippet="Valid content.")
                for i in range(6)
            ]

    class _UnusedFallback:
        name = "fallback"

        async def search(self, query: str, *, limit: int, account=None):  # type: ignore[no-untyped-def]
            calls["fallback"] += 1
            return []

    http = SafeHttpClient(resolve_dns=False, transport=httpx.MockTransport(lambda _r: httpx.Response(200)))
    engine = CompositeSearchEngine(http_client=http, fallback_providers=[_FullPrimary(), _UnusedFallback()], min_candidates_before_stop=5)
    res = asyncio.run(engine.search(SmartQueryProcessor().process("test query"), limit=10))
    assert len(res) == 6
    assert calls["primary"] == 1 and calls["fallback"] == 0


def test_empty_and_malformed_candidates_handled_safely() -> None:
    qp = SmartQueryProcessor()
    eng = BM25RankingEngine()
    assert eng.rank(qp.process("anything"), [], limit=10) == []

    weird = [
        CandidateDocument(url="https://example.org/minimal", title="", snippet="", published_date=None),
        CandidateDocument(url="https://example.org/bad-date", title="Valid Title", snippet="Some text about widgets.", published_date="not-a-date"),
    ]
    ranked = eng.rank(qp.process("widgets"), weird, limit=10)
    assert len(ranked) == 2
    assert all(0.0 <= r.trust <= 1.0 for r in ranked)
    assert all(r.date is None for r in ranked)


def test_all_11_role_profiles_expand_and_differentiate_same_vendor_query() -> None:
    qp = SmartQueryProcessor()
    required_roles = [
        "engineering", "security", "sales", "product", "marketing",
        "investor", "buyer", "operations", "journalist", "hr", "student",
    ]
    for role in required_roles:
        pq = qp.process("Kestrel Cloud Platform", role=role)
        assert len(pq.expanded_terms) >= 5, f"Missing/thin expansion for role={role}"

    docs = [
        CandidateDocument(url="https://docs.kestrel.example.com/api", title="Kestrel Cloud API Specification", snippet="Documentation, runtime limits, latency, and benchmark quota."),
        CandidateDocument(url="https://security.kestrel.example.com/advisory", title="Kestrel Cloud Security Advisory", snippet="CVE patch remediation, vulnerability bulletin, and tenant isolation."),
        CandidateDocument(url="https://ir.kestrel.example.com/10k", title="Kestrel Cloud FY2026 Form 10-K Filing", snippet="Audited annual report revenue, operating margin, and earnings disclosure."),
        CandidateDocument(url="https://learn.kestrel.example.edu/course", title="Kestrel Cloud Academic Course Tutorial", snippet="Textbook overview, lecture fundamentals, and beginner explanation."),
    ]
    eng = BM25RankingEngine(reference_date=date(2026, 12, 26))
    top_eng = eng.rank(qp.process("Kestrel Cloud", role="engineering"), docs, limit=4)[0].url
    top_sec = eng.rank(qp.process("Kestrel Cloud", role="security"), docs, limit=4)[0].url
    top_inv = eng.rank(qp.process("Kestrel Cloud", role="investor"), docs, limit=4)[0].url
    top_stu = eng.rank(qp.process("Kestrel Cloud", role="student"), docs, limit=4)[0].url
    assert top_eng == "https://docs.kestrel.example.com/api"
    assert top_sec == "https://security.kestrel.example.com/advisory"
    assert top_inv == "https://ir.kestrel.example.com/10k"
    assert top_stu == "https://learn.kestrel.example.edu/course"
