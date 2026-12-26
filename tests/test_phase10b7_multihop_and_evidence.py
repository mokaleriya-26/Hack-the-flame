"""Phase 10B.7: Deterministic offline tests for multi-hop query planning, gap-driven
retrieval, multi-source evidence verification, table row targeting, and headerless
multi-page PDF table continuation.
"""

from __future__ import annotations

import asyncio
from datetime import date
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from app.api.dependencies import get_find_service
from app.api.schemas import FindResponse
from app.config import Settings
from app.core.content_extractor import ExtractedSlice, StructuredContentExtractor
from app.core.evidence_verifier import DefaultEvidenceVerifier, verify_claims_across_sources
from app.core.query_planner import LightweightQueryPlanner, is_subquery_covered
from app.core.query_processor import SmartQueryProcessor
from app.core.ranking_engine import BM25RankingEngine
from app.core.search_engine import CandidateDocument, CompositeSearchEngine
from app.core.source_comparator import ComparableSource
from app.core.webpage_fetcher import FetchedPage
from app.main import create_app
from app.services.find_service import FindService
from app.utils.cache import SQLiteSearchCache
from app.utils.logging import redact_mapping
from app.utils.safe_http import SafeHttpClient, UnsafeURLError, validate_public_url


def _mock_http() -> SafeHttpClient:
    return SafeHttpClient(resolve_dns=False, transport=httpx.MockTransport(lambda _r: httpx.Response(200)))


def test_single_hop_stays_simple_and_multi_hop_generates_bounded_subqueries() -> None:
    qp = SmartQueryProcessor()
    planner = LightweightQueryPlanner(max_subqueries=2)

    single = planner.plan(qp.process("FastAPI request validation documentation", role="engineering"))
    assert not single.is_multi_hop
    assert single.subqueries == []
    assert single.primary_query == "FastAPI request validation documentation"

    cmp_plan = planner.plan(qp.process("Compare Alpha X100 latency and Beta Y200 latency", role="engineering"))
    assert cmp_plan.is_multi_hop
    assert len(cmp_plan.subqueries) == 2
    assert cmp_plan.primary_query == "Compare Alpha X100 latency and Beta Y200 latency"
    assert any("Alpha X100" in sq.query for sq in cmp_plan.subqueries)
    assert any("Beta Y200" in sq.query for sq in cmp_plan.subqueries)
    # Role terms MUST NOT contaminate primary or subquery strings.
    for text in [cmp_plan.primary_query] + [sq.query for sq in cmp_plan.subqueries]:
        assert "runtime" not in text.lower() and "quota" not in text.lower()

    # Multiple explicit identifiers preserved intact.
    cve_plan = planner.plan(qp.process("CVE-2024-5535 and CVE-2024-6119 affected versions", role="security"))
    assert cve_plan.is_multi_hop
    assert "CVE-2024-5535" in cve_plan.identifiers and "CVE-2024-6119" in cve_plan.identifiers
    assert len(cve_plan.subqueries) == 2
    assert any("CVE-2024-5535" in sq.query for sq in cve_plan.subqueries)
    assert any("CVE-2024-6119" in sq.query for sq in cve_plan.subqueries)

    # Hard cap respected even on 3-question input.
    multi_q = planner.plan(qp.process("What is RFC 9110? What is RFC 9111? What is RFC 9112?"))
    assert multi_q.is_multi_hop
    assert len(multi_q.subqueries) <= 2


def test_multihop_gap_retrieval_fills_missing_fact_and_never_calls_exa_unnecessarily() -> None:
    calls: list[tuple[str, str]] = []

    class _Primary:
        name = "tavily"

        async def search(self, query: str, *, limit: int, account=None):
            calls.append(("tavily", query))
            if "CVE-2024-6119" in query and "CVE-2024-5535" not in query:
                return [
                    CandidateDocument(
                        url="https://nvd.nist.gov/vuln/detail/CVE-2024-6119",
                        title="CVE-2024-6119 Affected Versions",
                        snippet="Official NVD record detailing affected versions 3.0.0 through 3.2.1.",
                        published_date="2024-09-03",
                        origin="tavily",
                    )
                ]
            # Primary query returns 5 clean canonical docs covering ONLY CVE-2024-5535.
            return [
                CandidateDocument(
                    url=f"https://nvd.nist.gov/vuln/detail/CVE-2024-5535?part={i}",
                    title=f"CVE-2024-5535 Advisory {i}",
                    snippet="Official NVD advisory for CVE-2024-5535 affected versions.",
                    published_date="2024-06-27",
                    origin="tavily",
                )
                for i in range(5)
            ]

    class _ExaSpy:
        name = "exa"

        async def search(self, query: str, *, limit: int, account=None):
            calls.append(("exa", query))
            return []

    engine = CompositeSearchEngine(
        http_client=_mock_http(),
        fallback_providers=[_Primary(), _ExaSpy()],
        multihop_enabled=True,
        multihop_max_subqueries=2,
    )
    pq = SmartQueryProcessor().process("CVE-2024-5535 and CVE-2024-6119 affected versions", role="security")
    items = asyncio.run(engine.search(pq, limit=10))

    urls = {c.url for c in items}
    assert any("CVE-2024-5535" in u for u in urls)
    assert "https://nvd.nist.gov/vuln/detail/CVE-2024-6119" in urls
    # Exa MUST NOT be called when primary pool was sufficient and clean.
    assert not any(p == "exa" for p, _ in calls)
    # Only the uncovered subquery (CVE-2024-6119) should have triggered a follow-up call!
    assert len(calls) == 2
    assert "CVE-2024-6119" in calls[1][1]
    assert "CVE-2024-5535" not in calls[1][1]
    # Provenance recorded safely.
    by_url = {c.url: c for c in items}
    assert by_url["https://nvd.nist.gov/vuln/detail/CVE-2024-6119"].metadata.get("retrieval_step") == "subquery"


def test_multihop_subquery_failure_isolated_and_single_hop_skips_extra_calls() -> None:
    calls: list[str] = []

    class _FlakyPrimary:
        name = "tavily"

        async def search(self, query: str, *, limit: int, account=None):
            calls.append(query)
            if len(calls) >= 2:
                raise httpx.ReadTimeout("subquery timed out")
            return [
                CandidateDocument(
                    url=f"https://docs.example.org/p{i}",
                    title=f"Alpha Guide {i}",
                    snippet="Documentation about Alpha X100 latency.",
                    origin="tavily",
                )
                for i in range(5)
            ]

    engine = CompositeSearchEngine(http_client=_mock_http(), fallback_providers=[_FlakyPrimary()], multihop_enabled=True)
    # Multi-hop query survives failing subquery cleanly.
    pq = SmartQueryProcessor().process("Compare Alpha X100 latency and Beta Y200 latency")
    items = asyncio.run(engine.search(pq, limit=10))
    assert len(items) == 5

    # Single-hop query issues exactly 1 provider call.
    calls.clear()
    pq_single = SmartQueryProcessor().process("Alpha X100 latency specification")
    asyncio.run(engine.search(pq_single, limit=10))
    assert len(calls) == 1


def test_multisource_evidence_verification_corroboration_copy_conflict_missing_stale() -> None:
    # 1. Exact copied mirror MUST NOT count as independent corroboration.
    claim = "Facility cooling upgraded to 18 MW capacity on 2026-04-10."
    shared_txt = "Official report confirms the facility cooling system was upgraded to 18 MW capacity on 2026-04-10."
    rep_copy = verify_claims_across_sources(
        claim,
        [
            ComparableSource("https://energy.example.gov/report", "Official Report", shared_txt, date="2026-04-10", trust=0.88),
            ComparableSource("https://mirror.example.net/cooling-copy", "Retitled Mirror", shared_txt, date="2026-04-11", trust=0.50),
        ],
    )
    assert rep_copy.status == "supported"
    assert rep_copy.supporting_clusters == 1
    assert not rep_copy.corroborated

    # 2. Genuine independent corroboration counts as 2 clusters.
    rep_indep = verify_claims_across_sources(
        claim,
        [
            ComparableSource("https://energy.example.gov/report", "Cooling Upgrade", shared_txt, date="2026-04-10", trust=0.88),
            ComparableSource(
                "https://engineering.example.edu/audit",
                "Independent Audit",
                "Our field audit measured the upgraded facility cooling capacity at 18 MW on 2026-04-10.",
                date="2026-04-15",
                trust=0.84,
            ),
        ],
    )
    assert rep_indep.status == "supported"
    assert rep_indep.supporting_clusters == 2
    assert rep_indep.corroborated
    assert all(r.quote in txt for r, txt in zip(rep_indep.records, [shared_txt, "Our field audit measured the upgraded facility cooling capacity at 18 MW on 2026-04-10."]))

    # 3. Contradictory numeric values + source dates surfaced clearly.
    rep_conflict = verify_claims_across_sources(
        "Warranty lasts 5 weeks",
        [
            ComparableSource("https://vendor.example.gov/warranty", "Official Warranty", "The standard warranty period lasts 5 weeks from delivery.", date="2026-08-01", trust=0.9),
            ComparableSource("https://blog.example.net/warranty", "Warranty Guide", "The standard warranty period lasts 17 weeks from delivery.", date="2025-02-01", trust=0.5),
        ],
    )
    assert rep_conflict.status == "contradictory"
    assert rep_conflict.conflicts
    assert "2026-08-01" in rep_conflict.summary and "2025-02-01" in rep_conflict.summary

    # 4. Missing evidence reported honestly with zero fabricated quotes.
    rep_missing = verify_claims_across_sources(
        "Lunar rover battery voltage specification",
        [
            ComparableSource("https://example.org/pasta", "Pasta Recipe", "Boil salted water for ten minutes before adding spaghetti.", date="2026-01-01"),
        ],
    )
    assert rep_missing.status == "missing_evidence"
    assert all(r.quote == "" for r in rep_missing.records)

    # 5. Superseded / stale evidence detected explicitly.
    ver = DefaultEvidenceVerifier()
    stale = ver.verify(
        "https://docs.example.org/v1-policy",
        "Effective 2022-01-01, policy timeout is 30 seconds. This policy is superseded by v2 effective 2026-01-01.",
        query="policy timeout seconds",
        source_date="2022-01-01",
    )
    assert stale.status == "superseded"
    assert stale.is_stale
    assert stale.source_date == "2022-01-01"
    assert any(w.code == "outdated" for w in stale.warnings)


def test_table_row_chunking_targets_exact_containing_row_chunk() -> None:
    rows = "".join(
        f"<tr><td>Country-{i}</td><td>{i}</td><td>{i * 2}</td><td>{i * 3}</td></tr>"
        for i in range(1, 55)
    )
    rows += "<tr><td>Valoria</td><td>19</td><td>21</td><td>17</td></tr>"
    html = (
        f"<html><head><title>Championship Records 1992</title></head><body>"
        f"<h1>Championship Records 1992</h1>"
        f"<p>Historical summary table of medal counts across nations.</p>"
        f"<table><caption>1992 Final Medal Table</caption>"
        f"<thead><tr><th>Nation</th><th>Gold</th><th>Silver</th><th>Bronze</th></tr></thead>"
        f"<tbody>{rows}</tbody></table></body></html>"
    ).encode("utf-8")

    page = FetchedPage(
        url="https://records.example.org/1992-medals",
        final_url="https://records.example.org/1992-medals",
        status_code=200,
        content_type="text/html; charset=utf-8",
        body=html,
    )
    ext = StructuredContentExtractor()
    all_slices, _, _ = ext.extract_all(page)
    table_slices = [s for s in all_slices if s.kind == "table"]
    assert len(table_slices) >= 2
    # Every chunk retains caption & column headers!
    for ts in table_slices:
        assert "1992 Final Medal Table" in ts.content
        assert "| Nation | Gold | Silver | Bronze |" in ts.content

    ranked = ext.rank_slices(all_slices, "Valoria gold medals 1992", max_outline=5, compact=True)
    top_slice = next(s for s in all_slices if s.slice_id == ranked[0].slice_id)
    assert top_slice.kind == "table"
    assert "Valoria | 19 | 21 | 17" in top_slice.content


def test_pdf_headerless_multipage_table_continuation_preserves_headers() -> None:
    pymupdf = pytest.importorskip("pymupdf")

    doc = pymupdf.open()
    # Page 1: bordered table WITH header row + caption.
    p1 = doc.new_page(width=600, height=400)
    p1.insert_text((40, 45), "Quarterly Regional Output (units)", fontsize=12)
    def _draw_table(page, y_top: float, data: list[list[str]]) -> None:
        xs = [40, 200, 340, 480]
        rh = 28
        for r_idx, row in enumerate(data):
            y0 = y_top + r_idx * rh
            for c_idx, cell in enumerate(row):
                rect = pymupdf.Rect(xs[c_idx], y0, xs[c_idx + 1], y0 + rh)
                page.draw_rect(rect, width=1.0)
                if cell:
                    page.insert_text((xs[c_idx] + 6, y0 + 18), cell, fontsize=10)

    _draw_table(
        p1,
        60,
        [
            ["Region", "Q1", "Q2"],
            ["North", "120", "145"],
            ["South", "98", "102"],
        ],
    )
    # Page 2: headerless continuation table (NO header row repeated, missing value left blank!).
    p2 = doc.new_page(width=600, height=400)
    _draw_table(
        p2,
        60,
        [
            ["East", "210", ""],
            ["West", "175", "188"],
        ],
    )
    pdf_bytes = doc.tobytes()
    doc.close()

    page = FetchedPage(
        url="https://stats.example.org/regional-output.pdf",
        final_url="https://stats.example.org/regional-output.pdf",
        status_code=200,
        content_type="application/pdf",
        body=pdf_bytes,
    )
    ext = StructuredContentExtractor()
    slices, _, _ = ext.extract_all(page)
    table_slices = [s for s in slices if s.kind == "table"]
    assert len(table_slices) >= 2
    p2_table = next(t for t in table_slices if "Page 2" in t.title)
    assert "cont. from p. 1" in p2_table.title
    assert "| Region | Q1 | Q2 |" in p2_table.content
    assert "East" in p2_table.content and "210" in p2_table.content
    assert "Quarterly Regional Output" in p2_table.title


def test_find_contract_caps_cache_ssrf_and_redaction_preserved(tmp_path: Path) -> None:
    calls = {"n": 0}

    class _Stub:
        name = "tavily"

        async def search(self, query: str, *, limit: int, account=None):
            calls["n"] += 1
            return [
                CandidateDocument(
                    url="https://datatracker.ietf.org/doc/html/rfc9110.html",
                    title="RFC 9110: HTTP Semantics",
                    snippet="Official IETF specification defining HTTP semantics.",
                    origin="tavily",
                ),
                CandidateDocument(
                    url="https://ietf.lantern.io/rfcs/rfc-9110.html",
                    title="RFC 9110: HTTP Semantics",
                    snippet="Official IETF specification defining HTTP semantics.",
                    origin="tavily",
                ),
            ]

    engine = CompositeSearchEngine(http_client=_mock_http(), fallback_providers=[_Stub()])
    cache = SQLiteSearchCache(tmp_path / "mh.db", enabled=True, ttl_seconds=300)
    settings = Settings(_env_file=None, app_env="test", data_dir=tmp_path / "d", log_dir=tmp_path / "l")
    app = create_app(settings)
    app.dependency_overrides[get_find_service] = lambda: FindService(
        query_processor=SmartQueryProcessor(),
        search_engine=engine,
        ranking_engine=BM25RankingEngine(reference_date=date(2026, 12, 26)),
        cache=cache,
    )

    with TestClient(app) as client:
        req = {"contract": "agent-search/1", "query": "RFC 9110 HTTP semantics", "role": "engineering", "freshness": None}
        r1 = client.post("/find", json=req)
        r2 = client.post("/find", json=req)
        assert r1.status_code == 200 and r2.status_code == 200
        assert calls["n"] == 1  # Cache hit skipped provider!
        parsed = FindResponse.model_validate(r1.json())
        # Canonical official source beats unofficial mirror at identical relevance!
        assert parsed.results[0].url == "https://datatracker.ietf.org/doc/html/rfc9110.html"
        assert len(r1.content) <= 65536

    with pytest.raises(UnsafeURLError):
        validate_public_url("http://127.0.0.1:8080/internal", resolve_dns=False)

    red = redact_mapping({"exa_api_key": "e-sec", "tavily_api_key": "t-sec", "x-api-key": "h-sec"})
    assert all(v == "[REDACTED]" for v in red.values())
