"""Lightweight explainable spam and low-quality content detector."""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from urllib.parse import urlparse

from app.core.trust_scorer import analyze_source_authenticity

_TOKEN_RE = re.compile(r"[A-Za-z0-9]+")
_CLICKBAIT_RE = re.compile(
    r"\b(you won'?t believe|shocking|secret trick|must read|mind[- ]?blowing|"
    r"top\s+\d+\s+(?:best|amazing|insane|ultimate)|100%\s+guaranteed|click\s+here)\b",
    re.IGNORECASE,
)
_AFFILIATE_RE = re.compile(
    r"\b(affiliate\s+link|commission|promo\s+code|coupon\s+code|use\s+code|"
    r"check\s+price|buy\s+now|limited[- ]time\s+offer|best\s+price\s+on\s+amazon)\b",
    re.IGNORECASE,
)
_LISTICLE_RE = re.compile(
    r"\b(compared\s+by\s+experts|alternatives\s+to|pros\s+and\s+cons|"
    r"ultimate\s+guide|complete\s+guide|which\s+is\s+better|"
    r"top\s+\d+\s+(?:picks|tools|options|services|platforms|queues|providers)|"
    r"best\s+[a-z0-9\s]{1,25}\s+in\s+20\d{2}|"
    r"\d+\s+best\s+[a-z0-9]+)\b",
    re.IGNORECASE,
)
_MEASURED_EVIDENCE_RE = re.compile(
    r"\b(i\s+(?:ran|tested|benchmarked|measured)|we\s+(?:ran|tested|benchmarked|measured)|"
    r"methodology|workload|hardware|p95|p99|throughput|latency|"
    r"\d+(?:\.\d+)?\s*(?:ms|sec|jobs?/day|jobs?/s|ops/s|req/s|rps|qps|mb|gb))\b",
    re.IGNORECASE,
)
_UNSUBSTANTIATED_HYPE_METRIC_RE = re.compile(
    r"\b(?:\d{2,4}x\s+(?:faster|better|cheaper|quicker|more\s+powerful)|"
    r"99\.99\d*%\s+guaranteed|zero\s+latency\s+guaranteed|infinite\s+scale)\b",
    re.IGNORECASE,
)
_COPIED_OR_SCRAPED_RE = re.compile(
    r"\b(copied\s+from|republished\s+(?:from|with\s+permission)|syndicated\s+from|"
    r"originally\s+(?:published|posted)\s+(?:on|at)|auto[- ]generated\s+(?:article|summary|post)|"
    r"homework\s+help|unlock\s+this\s+answer|view\s+the\s+full\s+answer|"
    r"get\s+a\s+free\s+expert\s+answer)\b",
    re.IGNORECASE,
)
_OFFICIAL_NOTICE_PATH_RE = re.compile(r"/(?:notices?|recalls?|advisories|bulletins?|alerts?)/", re.IGNORECASE)
_NOTICE_ID_OR_DATE_RE = re.compile(r"(?:\b(?:lot|batch|model|serial)\s+[A-Z0-9\-]+|\b20\d{2}-\d{2}-\d{2}\b)", re.IGNORECASE)
_EXCESSIVE_PUNCT_RE = re.compile(r"[!?]{3,}")
_SUSPICIOUS_QUERY_RE = re.compile(r"(aff(?:iliate)?_id=|click_id=|subid=|coupon=|redirect=)", re.IGNORECASE)


@dataclass(slots=True)
class SpamAssessment:
    """Spam score (`0.0` clean to `1.0` severe), signals, and explanation."""

    spam_score: float
    penalty: float
    signals: list[str] = field(default_factory=list)
    explanation: str = "No strong spam signals detected."


class SpamDetector:
    """Heuristic spam/low-quality detector that avoids punishing normal commercial pages."""

    def __init__(self, penalty_weight: float = 0.35) -> None:
        self.penalty_weight = penalty_weight

    def assess(
        self,
        *,
        url: str,
        title: str = "",
        snippet: str = "",
        body_text: str | None = None,
    ) -> SpamAssessment:
        combined = f"{title} {snippet} {body_text or ''}".strip()
        tokens = [t.lower() for t in _TOKEN_RE.findall(combined) if len(t) >= 3]
        signals: list[str] = []
        score = 0.0

        # 1. Keyword stuffing / repetition ratio
        if len(tokens) >= 12:
            counts = Counter(tokens)
            most_common_count = counts.most_common(1)[0][1]
            ratio = most_common_count / len(tokens)
            if ratio >= 0.22:
                score += min(0.40, ratio * 1.4)
                signals.append("keyword_stuffing")

        # 2. Repetitive 3-grams (generated/template filler; exempt structured official notices)
        is_structured_notice = bool(_OFFICIAL_NOTICE_PATH_RE.search(url or "")) and bool(_NOTICE_ID_OR_DATE_RE.search(combined))
        if len(tokens) >= 18 and not is_structured_notice:
            trigrams = [tuple(tokens[i : i + 3]) for i in range(len(tokens) - 2)]
            repeated = sum(1 for c in Counter(trigrams).values() if c >= 3)
            if repeated >= 1:
                score += min(0.25, 0.12 * repeated)
                signals.append("repetitive_phrases")

        # 2b. Conservative repeated-bigram stuffing in short titles/snippets (e.g. SEO spam).
        if 12 <= len(tokens) <= 80 and not is_structured_notice:
            _bg_stop = {"the", "and", "for", "with", "that", "this", "from", "are", "was", "you", "your", "can", "will", "not", "but", "into", "about", "our", "all"}
            bigrams = [
                (tokens[i], tokens[i + 1])
                for i in range(len(tokens) - 1)
                if tokens[i] not in _bg_stop and tokens[i + 1] not in _bg_stop and tokens[i] != tokens[i + 1]
            ]
            if bigrams:
                bg_counts = Counter(bigrams)
                top_bg_count = bg_counts.most_common(1)[0][1]
                if top_bg_count >= 3 and (top_bg_count * 2) / len(tokens) >= 0.18:
                    score += min(0.26, 0.06 * top_bg_count)
                    signals.append("bigram_stuffing")

        # 3. Clickbait / hype title patterns
        if _CLICKBAIT_RE.search(title) or _EXCESSIVE_PUNCT_RE.search(title):
            score += 0.22
            signals.append("clickbait_title")

        # 3b. Generic SEO listicle / unsubstantiated comparison fluff (skip when measured evidence is present).
        listicle_hits = _LISTICLE_RE.findall(combined)
        if listicle_hits and len(_MEASURED_EVIDENCE_RE.findall(combined)) < 2:
            score += min(0.28, 0.14 * len({h.lower() for h in listicle_hits}))
            signals.append("generic_listicle")

        # 3c. Unsubstantiated hype metrics without real methodology/measurements
        hype_hits = _UNSUBSTANTIATED_HYPE_METRIC_RE.findall(combined)
        if hype_hits and len(_MEASURED_EVIDENCE_RE.findall(combined)) < 2:
            score += min(0.24, 0.14 * len({h.lower() for h in hype_hits}))
            signals.append("unsubstantiated_metrics")

        # 3d. Copied, syndicated, auto-generated, or homework-wrapper cues
        copy_hits = _COPIED_OR_SCRAPED_RE.findall(combined)
        if copy_hits:
            score += min(0.28, 0.16 * len({h.lower() for h in copy_hits}))
            signals.append("copied_or_wrapper")

        # 4. Affiliate-heavy wording (avoid penalizing a substantive review for a single disclosure)
        affiliate_hits = _AFFILIATE_RE.findall(combined)
        measured_count = len(_MEASURED_EVIDENCE_RE.findall(combined))
        if affiliate_hits and (len(affiliate_hits) >= 2 or measured_count < 2):
            score += min(0.30, 0.12 * len({h.lower() for h in affiliate_hits}))
            signals.append("affiliate_heavy")

        # 5. Very thin content
        if len(snippet.strip()) < 20 and not body_text:
            score += 0.08
            signals.append("thin_snippet")

        # 6. Suspicious URL redirect / affiliate query parameters or deceptive host/wrapper
        parsed = urlparse(url)
        if _SUSPICIOUS_QUERY_RE.search(parsed.query or ""):
            score += 0.20
            signals.append("suspicious_url_params")
        auth = analyze_source_authenticity(url, title=title, snippet=snippet)
        if auth.kind == "lookalike_suspicious":
            score += 0.26
            signals.append("deceptive_lookalike")
        elif auth.kind == "wrapper":
            score += 0.18
            signals.append("proxy_wrapper")
        elif auth.kind == "shortener":
            score += 0.15
            signals.append("url_shortener")

        # 7. Title/snippet mismatch (only flag when both are substantive and share no 4-char stem)
        title_stems = {t[:4].lower() for t in _TOKEN_RE.findall(title) if len(t) >= 4}
        snippet_stems = {t[:4].lower() for t in _TOKEN_RE.findall(snippet) if len(t) >= 4}
        if len(title_stems) >= 4 and len(snippet_stems) >= 12:
            if not (title_stems & snippet_stems):
                score += 0.12
                signals.append("title_snippet_mismatch")

        clamped = round(max(0.0, min(1.0, score)), 4)
        penalty = round(clamped * self.penalty_weight, 4)
        if not signals:
            explanation = "No strong spam signals detected."
        else:
            explanation = "Detected low-quality signals: " + ", ".join(signals) + "."

        return SpamAssessment(
            spam_score=clamped,
            penalty=penalty,
            signals=signals,
            explanation=explanation,
        )
