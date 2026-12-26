"""Offline tests for SmartQueryProcessor, BM25, trust, freshness, spam, and combined ranking."""

from __future__ import annotations

from datetime import date

from app.core.freshness_checker import DefaultFreshnessChecker, extract_iso_date
from app.core.query_processor import SmartQueryProcessor
from app.core.ranking_engine import BM25RankingEngine
from app.core.search_engine import CandidateDocument
from app.core.spam_detector import SpamDetector
from app.core.trust_scorer import TrustScorer


def test_smart_query_processor_preserves_query_and_expands_roles() -> None:
    proc = SmartQueryProcessor()

    finance = proc.process(
        '  "Cloudflare Workers"   paid plan 2026  ',
        role="finance",
        max_age_days=30,
    )
    assert finance.normalized_query == '"Cloudflare Workers" paid plan 2026'
    assert "Cloudflare Workers" in finance.exact_phrases
    assert "2026" in finance.dates_mentioned
    assert finance.prefers_freshness is True
    assert any(t in finance.expanded_terms for t in ("pricing", "cost", "billing", "monthly"))
    assert finance.search_string(include_role_terms=True).startswith(finance.normalized_query)

    eng = proc.process("Cloudflare Workers paid plan", role="engineering")
    assert any(t in eng.expanded_terms for t in ("memory", "cpu", "runtime", "limits"))

    sec = proc.process("Cloudflare Workers paid plan", role="security")
    assert any(t in sec.expanded_terms for t in ("isolation", "security", "vulnerability"))

    relief = proc.process("what is a mobile kitchen", role="disaster relief coordinator")
    assert any(t in relief.expanded_terms for t in ("emergency", "disaster", "relief"))

    festival = proc.process("what is a mobile kitchen", role="planner of a large open-air festival")
    assert any(t in festival.expanded_terms for t in ("event", "catering", "crowd"))

    official = proc.process("what is a mobile kitchen", role="local official")
    assert any(t in official.expanded_terms for t in ("safety", "health", "permit"))

    empty_role = proc.process("Rafiyev v. Mukasey", role=None)
    assert empty_role.expanded_terms == []
    assert "Rafiyev v. Mukasey" in empty_role.entities

    generic_role = proc.process("test query", role="general")
    assert generic_role.expanded_terms == []

    unknown_role = proc.process("water pump fix", role="marine surveyor")
    assert "marine" in unknown_role.expanded_terms
    assert "surveyor" in unknown_role.expanded_terms


def test_bm25_ranks_exact_and_role_relevant_above_irrelevant_and_stuffed() -> None:
    proc = SmartQueryProcessor()
    engine = BM25RankingEngine(reference_date=date(2026, 12, 26))

    candidates = [
        CandidateDocument(
            url="https://docs.example.com/workers/pricing",
            title="Workers Paid Plan Pricing and Billing",
            snippet="Monthly minimum charge is $5 with additional request usage pricing and billing terms.",
            published_date="2026-11-01",
        ),
        CandidateDocument(
            url="https://docs.example.com/workers/limits",
            title="Workers Runtime Limits",
            snippet="Memory limits per isolate, CPU time limits per request, and runtime architecture specs.",
            published_date="2026-11-01",
        ),
        CandidateDocument(
            url="https://security.example.com/workers/isolation",
            title="Workers Security and Tenant Isolation",
            snippet="V8 isolate sandbox keeps customers apart with rapid vulnerability patch remediation.",
            published_date="2026-11-01",
        ),
        CandidateDocument(
            url="https://spam.example.net/deals/workers",
            title="TOP 10 BEST Cloudflare Workers!!! CLICK HERE",
            snippet=(
                "workers workers workers workers workers workers workers workers workers "
                "affiliate link promo code buy now workers workers workers"
            ),
            published_date="2026-12-01",
        ),
        CandidateDocument(
            url="https://cooking.example.org/pasta",
            title="Homemade Tomato Pasta",
            snippet="Boil salted water and simmer garlic with basil for twenty minutes.",
            published_date="2026-12-01",
        ),
    ]

    fin_ranked = engine.rank(proc.process("Cloudflare Workers paid plan", role="finance"), candidates, limit=5)
    assert fin_ranked[0].url == "https://docs.example.com/workers/pricing"
    assert fin_ranked[-1].url in {"https://cooking.example.org/pasta", "https://spam.example.net/deals/workers"}

    eng_ranked = engine.rank(proc.process("Cloudflare Workers paid plan", role="engineering"), candidates, limit=5)
    assert eng_ranked[0].url == "https://docs.example.com/workers/limits"

    sec_ranked = engine.rank(proc.process("Cloudflare Workers paid plan", role="security"), candidates, limit=5)
    assert sec_ranked[0].url == "https://security.example.com/workers/isolation"

    # Spam must always rank below the legitimate docs.
    urls = [r.url for r in fin_ranked]
    assert urls.index("https://spam.example.net/deals/workers") > urls.index(
        "https://docs.example.com/workers/pricing"
    )

    # Determinism check
    fin_ranked_again = engine.rank(proc.process("Cloudflare Workers paid plan", role="finance"), candidates, limit=5)
    assert [r.url for r in fin_ranked] == [r.url for r in fin_ranked_again]
    assert [r.score for r in fin_ranked] == [r.score for r in fin_ranked_again]


def test_trust_scorer_is_explainable_and_calibrated() -> None:
    scorer = TrustScorer()

    docs = scorer.score(
        url="https://developers.example.com/reference/benchmarks",
        title="Official Documentation: Measured Queue Benchmark",
        snippet="Measured p99 latency of 12 ms at 1000 req/s with full methodology.",
        published_date="2026-10-10",
    )
    affiliate = scorer.score(
        url="http://deals.example.net/sponsored/top-queues",
        title="Top 10 Best Queues to Buy Now",
        snippet="Sponsored post with affiliate promo code and guaranteed results.",
        published_date=None,
    )
    sparse = scorer.score(url="https://unknown.example.org/page", title="Notes", snippet="Hi")

    assert 0.0 <= docs.score <= 1.0
    assert docs.score > affiliate.score
    assert docs.confidence == "high"
    assert sparse.confidence == "low"
    assert docs.score < 1.0  # never blind 1.0


def test_freshness_checker_handles_dates_windows_history_and_contradictions() -> None:
    checker = DefaultFreshnessChecker()
    ref = date(2026, 12, 26)

    assert extract_iso_date("Published 2026-11-15") == "2026-11-15"
    assert extract_iso_date("Effective 15 December 2026") == "2026-12-15"
    assert extract_iso_date("Dec 15, 2026") == "2026-12-15"
    assert extract_iso_date("Wed, 21 Oct 2015 07:28:00 GMT") == "2015-10-21"
    assert extract_iso_date("no date here at all") is None

    # Missing date is never fabricated.
    missing = checker.assess("No date in this text.", declared_date=None, reference_date=ref)
    assert missing.effective_date is None

    # Fresh vs stale within max_age_days=30
    recent = checker.assess("Report.", declared_date="2026-12-10", max_age_days=30, reference_date=ref)
    stale = checker.assess("Report.", declared_date="2025-01-01", max_age_days=30, reference_date=ref)
    assert recent.freshness_score > stale.freshness_score
    assert stale.is_outdated is True
    assert any(w.code == "outdated" for w in stale.warnings)

    # Historical query does not penalize old authoritative material as outdated.
    hist = checker.assess(
        "Court opinion ruling.",
        declared_date="2008-08-05",
        is_historical=True,
        reference_date=ref,
    )
    assert hist.is_outdated is False
    assert hist.freshness_score >= 0.65

    # Contradictory metadata vs prose date emits warning.
    contra = checker.assess(
        "Amended on 2026-12-01.",
        declared_date="2024-01-10",
        reference_date=ref,
    )
    assert contra.contradictory_dates is True
    assert contra.warnings

    # Crawl/Last-Modified header must not make amended legal content look fully current.
    mod_legal = checker.assess(
        "This section was superseded and amended last year.",
        declared_date=None,
        last_modified="2026-12-25",
        reference_date=ref,
    )
    assert mod_legal.freshness_score <= 0.55


def test_spam_detector_flags_bad_signals_without_hurting_clean_pages() -> None:
    detector = SpamDetector()

    clean = detector.assess(
        url="https://docs.example.com/pricing",
        title="Product Pricing Overview",
        snippet="Standard commercial plan costs $20 per month with predictable usage billing.",
    )
    spam = detector.assess(
        url="https://promo.example.net/go?aff_id=99&redirect=x",
        title="SHOCKING Top 10 Best Secrets!!!",
        snippet=(
            "buy now promo code affiliate link buy now promo code affiliate link "
            "queue queue queue queue queue queue queue queue queue queue"
        ),
    )

    assert clean.spam_score == 0.0
    assert spam.spam_score > 0.5
    assert "clickbait_title" in spam.signals
    assert "affiliate_heavy" in spam.signals
    assert "suspicious_url_params" in spam.signals
    assert spam.penalty > 0.0


def test_explanations_stay_honest_about_snippet_only_scoring() -> None:
    proc = SmartQueryProcessor()
    engine = BM25RankingEngine()
    items = engine.rank(
        proc.process("ferry weekend timetable"),
        [
            CandidateDocument(
                url="https://example.org/ferry",
                title="Pine Harbor ferry timetable",
                snippet="Sat/Sun departures at 09:00 and 14:00.",
            )
        ],
    )
    assert len(items) == 1
    assert len(items[0].why) <= 300
    assert "snippet" in items[0].why.lower()
    assert items[0].date is None
