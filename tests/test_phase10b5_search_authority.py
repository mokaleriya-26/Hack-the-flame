"""Phase 10B.5: Offline evaluation suite for search authority, spam/mirror detection,
freshness/supersession ranking, and provider fallback merging.

Strictly uses unrelated synthetic domains, products, and reports.
"""

from __future__ import annotations

import asyncio
from datetime import date

import httpx

from app.api.schemas import FindRequest, SourceHint
from app.core.freshness_checker import DefaultFreshnessChecker
from app.core.query_processor import SmartQueryProcessor
from app.core.ranking_engine import BM25RankingEngine
from app.core.search_engine import CandidateDocument, CompositeSearchEngine
from app.core.source_comparator import ComparableSource, SourceComparator
from app.core.spam_detector import SpamDetector
from app.core.trust_scorer import TrustScorer
from app.services.find_service import FindService
from app.utils.safe_http import SafeHttpClient


def test_official_primary_and_standards_beat_seo_listicle_and_spam_keyword_stuffing() -> None:
    proc = SmartQueryProcessor()
    eng = BM25RankingEngine(reference_date=date(2026, 12, 26))
    trust = TrustScorer()
    spam = SpamDetector()

    official = CandidateDocument(
        url="https://www.ietf.org/rfc/rfc9110.html",
        title="RFC 9110 HTTP Semantics Specification",
        snippet="Official standards specification defining idempotent HTTP methods and caching headers.",
        published_date="2022-06-01",
    )
    listicle = CandidateDocument(
        url="https://toppicks.example.net/best-http-guides",
        title="Top 10 Best HTTP Guides Compared by Experts in 2026",
        snippet="Ultimate guide with pros and cons and alternatives to standard HTTP specifications.",
        published_date="2026-11-01",
    )
    stuffed = CandidateDocument(
        url="https://seo-farm.example.net/http-http",
        title="HTTP Semantics HTTP HTTP HTTP Specification",
        snippet="http semantics http semantics http semantics http semantics http semantics http semantics",
        published_date="2026-12-01",
    )
    assert trust.score(url=official.url, title=official.title, snippet=official.snippet).score > trust.score(
        url=listicle.url, title=listicle.title, snippet=listicle.snippet
    ).score
    assert "keyword_stuffing" in spam.assess(url=stuffed.url, title=stuffed.title, snippet=stuffed.snippet).signals
    ranked = eng.rank(proc.process("HTTP semantics specification"), [stuffed, listicle, official], limit=3)
    assert ranked[0].url == official.url


def test_original_court_opinion_beats_headnote_and_homework_wrapper() -> None:
    proc = SmartQueryProcessor()
    eng = BM25RankingEngine(reference_date=date(2026, 12, 26))

    opinion = CandidateDocument(
        url="https://courts.example.gov/opinions/2025/sato-v-transit",
        title="Sato v. Regional Transit, 410 F.4th 88 (9th Cir. 2025)",
        snippet="Opinion of the Court holding that statutory notice deadlines require written delivery.",
        published_date="2025-05-10",
    )
    headnote = CandidateDocument(
        url="https://summaries.example.net/sato-digest",
        title="Sato v. Regional Transit Headnote & Editorial Summary",
        snippet="Case digest and editorial summary copied from court filings.",
        published_date="2026-01-10",
    )
    homework = CandidateDocument(
        url="https://studyhelp.example.net/questions/sato",
        title="Homework Help: Sato v. Regional Transit",
        snippet="Unlock this answer! View the full answer for statutory notice deadlines.",
        published_date="2026-02-01",
    )

    ranked = eng.rank(proc.process("Sato v. Regional Transit statutory notice opinion"), [homework, headnote, opinion], limit=3)
    assert ranked[0].url == opinion.url


def test_small_credible_specialist_beats_weak_popular_and_single_affiliate_not_spam() -> None:
    trust = TrustScorer()
    spam = SpamDetector()

    small_lab = CandidateDocument(
        url="https://micro-optics-notes.org/bench/lens-mtf",
        title="Measured MTF benchmark across four prime lenses",
        snippet="We tested 4 lenses on ISO-12233 charts; p95 contrast dropped 12% at f/8 with 24 ms shutter.",
        published_date="2026-10-12",
    )
    fluff = CandidateDocument(
        url="https://megablog.example.com/lenses",
        title="Top 10 Best Camera Lenses in 2026",
        snippet="Ultimate guide: pros and cons, buy now with promo code LENS10!",
        published_date="2026-11-15",
    )
    # Single affiliate disclosure inside a substantive measured report must NOT be flagged affiliate_heavy.
    review_with_disclosure = spam.assess(
        url="https://indie-hardware.org/reviews/ssd",
        title="NVMe throughput test on 3 drives",
        snippet="We measured 1420 MB/s read, p99 latency 18 ms across n=500 workload runs. May include one affiliate link.",
    )
    assert "affiliate_heavy" not in review_with_disclosure.signals
    assert trust.score(url=small_lab.url, title=small_lab.title, snippet=small_lab.snippet).score > trust.score(
        url=fluff.url, title=fluff.title, snippet=fluff.snippet
    ).score


def test_copied_mirror_demoted_behind_original_and_not_counted_as_corroboration() -> None:
    shared_snippet = (
        "Municipal ferry tariffs adjusted upward by 8% effective 2026-11-01 across all harbor passenger vessels."
    )

    class _StubProvider:
        name = "stub"

        async def search(self, query: str, *, limit: int, account=None):  # type: ignore[no-untyped-def]
            return [
                CandidateDocument(
                    url="https://mirror-news.example.net/ferry-copy",
                    title="Ferry Tariff Update",
                    snippet=f"Syndicated from Harbor Authority. {shared_snippet}",
                    published_date="2026-11-02",
                ),
                CandidateDocument(
                    url="https://harbor-authority.example.gov/notices/ferry-tariff",
                    title="Official Harbor Ferry Tariff Notice",
                    snippet=shared_snippet,
                    published_date="2026-11-01",
                ),
            ]

    http = SafeHttpClient(resolve_dns=False, transport=httpx.MockTransport(lambda _r: httpx.Response(200)))
    svc = FindService(
        query_processor=SmartQueryProcessor(),
        search_engine=CompositeSearchEngine(http_client=http, fallback_providers=[_StubProvider()]),
        ranking_engine=BM25RankingEngine(reference_date=date(2026, 12, 26)),
        source_comparator=SourceComparator(),
    )
    resp = asyncio.run(svc.find(FindRequest(contract="agent-search/1", query="harbor ferry tariff 2026")))
    assert resp.results[0].url == "https://harbor-authority.example.gov/notices/ferry-tariff"

    # Mirror must NOT inflate independent cluster count.
    rep = SourceComparator().compare(
        [
            ComparableSource("https://harbor-authority.example.gov/n1", "Ferry Tariff", shared_snippet, date="2026-11-01", trust=0.9),
            ComparableSource("https://mirror-a.example.net/n1", "Ferry Tariff", shared_snippet, date="2026-11-02", trust=0.5),
            ComparableSource("https://mirror-b.example.net/n1", "Ferry Tariff", shared_snippet, date="2026-11-03", trust=0.5),
        ]
    )
    assert rep.independent_clusters == 1


def test_freshness_replaced_by_future_undated_and_historical_query() -> None:
    checker = DefaultFreshnessChecker()
    ref = date(2026, 12, 26)

    # Replaced-by status treated as outdated and capped <= 0.30.
    replaced = checker.assess(
        "This guideline was replaced by Revision 4 on 2026-09-01.",
        declared_date="2026-01-10",
        reference_date=ref,
        prefers_freshness=True,
    )
    assert replaced.is_outdated
    assert replaced.freshness_score <= 0.30
    assert "replaced" in replaced.status_flags

    # Future effective date stays slightly below currently active recent rule.
    active = checker.assess("Effective date: 2026-12-01.", declared_date="2026-12-01", reference_date=ref, prefers_freshness=True)
    future = checker.assess("Effective date: 2027-06-01.", reference_date=ref, prefers_freshness=True)
    assert active.freshness_score > future.freshness_score

    # Incidental body-text date (no metadata/label) MUST NOT fabricate publication date on non-historical queries.
    incidental = checker.assess("The bridge originally opened on 1995-04-12 and handles daily commuters.", reference_date=ref)
    assert incidental.effective_date is None

    # Historical query does NOT penalize older authoritative document.
    hist_old = checker.assess("Charter adopted on 1992-05-01.", declared_date="1992-05-01", reference_date=ref, is_historical=True)
    assert hist_old.freshness_score >= 0.70 and not hist_old.is_outdated


def test_composite_search_merges_fallback_when_primary_returns_too_few_results() -> None:
    class _SmallPrimary:
        name = "small_primary"

        async def search(self, query: str, *, limit: int, account=None):  # type: ignore[no-untyped-def]
            return [
                CandidateDocument(
                    url="https://primary.example.org/doc-1",
                    title="Primary Doc 1",
                    snippet="Directly relevant primary source.",
                    origin=self.name,
                ),
            ]

    class _FallbackProvider:
        name = "fallback_b"

        async def search(self, query: str, *, limit: int, account=None):  # type: ignore[no-untyped-def]
            return [
                CandidateDocument(
                    url=f"https://fallback.example.org/doc-{i}",
                    title=f"Fallback Doc {i}",
                    snippet="Additional diverse candidate.",
                    origin=self.name,
                )
                for i in range(1, 7)
            ]

    http = SafeHttpClient(resolve_dns=False, transport=httpx.MockTransport(lambda _r: httpx.Response(200)))
    engine = CompositeSearchEngine(
        http_client=http,
        fallback_providers=[_SmallPrimary(), _FallbackProvider()],
        min_candidates_before_stop=5,
    )
    items = asyncio.run(engine.search(SmartQueryProcessor().process("distributed cache eviction"), limit=10))
    urls = [c.url for c in items]
    # Primary result MUST be preserved AND merged with fallback candidates.
    assert "https://primary.example.org/doc-1" in urls
    assert any("fallback.example.org" in u for u in urls)
    assert len(items) >= 5
    # Origin provenance preserved.
    by_url = {c.url: c.origin for c in items}
    assert by_url["https://primary.example.org/doc-1"] == "small_primary"
