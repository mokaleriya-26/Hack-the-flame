"""Phase 10B.33 regression tests for where/behind multi-hop, polarity verbs, soft login walls, and bigram spam."""

from __future__ import annotations

from app.core.evidence_verifier import DefaultEvidenceVerifier
from app.core.query_planner import LightweightQueryPlanner
from app.core.query_processor import SmartQueryProcessor
from app.core.spam_detector import SpamDetector
from app.core.webpage_fetcher import detect_login_wall


def test_where_and_behind_multihop_detection_and_single_hop_control() -> None:
    qp = SmartQueryProcessor()
    planner = LightweightQueryPlanner()

    p_where = planner.plan(
        qp.process("Which river flows through the capital of the country where the 2024 Olympics were held?")
    )
    assert p_where.is_multi_hop is True
    assert p_where.reason == "bridge_hop"
    assert len(p_where.subqueries) == 2
    assert "2024 olympics" in p_where.subqueries[0].query.lower()

    p_behind = planner.plan(qp.process("What year was the CEO of the company behind ChatGPT born?"))
    assert p_behind.is_multi_hop is True
    assert p_behind.reason == "bridge_hop"
    assert len(p_behind.subqueries) == 2
    assert "chatgpt" in p_behind.subqueries[0].query.lower()
    assert "ceo" in p_behind.subqueries[1].query.lower()

    # Single-hop control must stay single-hop.
    p_ctrl = planner.plan(qp.process("What is the capital of France?"))
    assert p_ctrl.is_multi_hop is False


def test_evidence_verifier_detects_negated_announcement_without_false_positive() -> None:
    ev = DefaultEvidenceVerifier()

    denied = ev.verify(
        url="https://example.org/rumor",
        content="Some analysts speculate that Acme might expand to Berlin in 2027, though Acme has not announced plans.",
        query="Did Acme announce expansion to Berlin in 2027?",
    )
    assert denied.status == "contradictory"
    assert "polarity_tension" in denied.conflicts

    confirmed = ev.verify(
        url="https://acme.com/press",
        content="Acme officially announced expansion to Berlin in 2027 with a new engineering hub.",
        query="Did Acme announce expansion to Berlin in 2027?",
    )
    assert confirmed.status == "supported"
    assert confirmed.conflicts == []


def test_detect_login_wall_strips_layout_chrome_without_flagging_long_articles() -> None:
    nav_filler = " ".join(["Menu Home Docs Pricing Blog Support About Legal Privacy Terms"] * 45)
    soft_wall = (
        f"<html><body><nav>{nav_filler}</nav>"
        "<main><h1>Members only</h1><p>Please sign in to continue reading this article.</p></main>"
        f"<footer>{nav_filler}</footer></body></html>"
    )
    assert detect_login_wall(soft_wall, 200) is True

    # Long public article (> 1800 chars of real main content) with a footer sign-in link must NOT trigger.
    article_body = "Detailed technical documentation explaining HTTP semantics and caching behavior. " * 40
    public_page = (
        f"<html><body><main><h1>HTTP Caching Guide</h1><p>{article_body}</p></main>"
        "<footer><p>Please sign in to save bookmarks.</p></footer></body></html>"
    )
    assert detect_login_wall(public_page, 200) is False


def test_spam_detector_catches_bigram_stuffing_without_penalizing_docs() -> None:
    sd = SpamDetector()
    stuffed = sd.assess(
        url="https://quick-answers-hub.biz/best-cloud-queue-2026",
        title="Best Cloud Queue Solution Guide for Modern Teams",
        snippet=(
            "Looking for the best cloud queue? Cloud queue tools help scale cloud queue "
            "workflows fast. Click to compare cloud queue options today."
        ),
    )
    assert "bigram_stuffing" in stuffed.signals
    assert stuffed.spam_score > 0.0

    legit = sd.assess(
        url="https://docs.python.org/3/library/asyncio-queue.html",
        title="Queues — Python 3.13 documentation",
        snippet=(
            "asyncio queues are designed to be similar to classes of the queue module. "
            "Although asyncio queues are not thread-safe, they are designed to be used specifically in async/await code."
        ),
    )
    assert "bigram_stuffing" not in legit.signals
