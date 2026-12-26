"""Explainable, configurable source trust and authority scoring."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from urllib.parse import urlparse

_MEASURED_DATA_RE = re.compile(
    r"(?:\b\d+(?:\.\d+)?\s*(?:ms|us|µs|sec|seconds?|jobs?/day|jobs?/s|ops/s|req/s|rps|qps|mb|gb|kb|tb|p50|p95|p99)\b|"
    r"\b(?:p50|p95|p99)\s*[:=]?\s*\d+(?:\.\d+)?\s*(?:ms|s)?\b|"
    r"\bn\s*=\s*\d+(?:,\d{3})*\b|"
    r"\b(?:i|we)\s+(?:ran|tested|benchmarked|measured)\b[^.]{0,80}\d+)",
    re.IGNORECASE,
)
_PRIMARY_EVIDENCE_RE = re.compile(
    r"\b(experiment|dataset|statute|opinion|ruling|judgment|holding|"
    r"rfc\s*\d+|doi\s*:|peer[- ]reviewed|official\s+documentation|release\s+notes|"
    r"specification|changelog|security\s+advisory|recall\s+notice|safety\s+notice|"
    r"form\s+10[- ]?[kq]|annual\s+report|quarterly\s+report|sec\s+filing|press\s+release|"
    r"standard\s+(?:iso|ieee|w3c|ietf|nist)|"
    r"court\s+of\s+appeals|supreme\s+court|reproducible|workload|hardware|"
    r"\d+\s+F\.\s*(?:2d|3d|4th)\s+\d+|\d+\s+U\.S\.\s+\d+|\d+\s+S\.\s*Ct\.\s+\d+)\b",
    re.IGNORECASE,
)
_SECONDARY_SUMMARY_RE = re.compile(
    r"\b(headnote|editorial\s+summary|case\s+digest|syndicated\s+from|republished\s+from|"
    r"originally\s+published\s+(?:on|at)|copied\s+from|homework\s+help|study\s+guide|"
    r"unlock\s+this\s+answer|view\s+the\s+full\s+answer|ai[- ]generated\s+summary)\b",
    re.IGNORECASE,
)
_FORUM_UGC_RE = re.compile(
    r"/(?:forum|forums|thread|threads|discussions?|questions?|community|comments?)/",
    re.IGNORECASE,
)
_STANDARDS_DOMAIN_RE = re.compile(
    r"(?:^|\.)(?:rfc-editor\.org|w3\.org|ietf\.org|iso\.org|ieee\.org|nist\.gov|ecfr\.gov|sec\.gov)$",
    re.IGNORECASE,
)
_BUZZWORD_ONLY_RE = re.compile(r"\b(benchmark|measured|methodology|performance)\b", re.IGNORECASE)
_LOW_TRUST_TEXT_RE = re.compile(
    r"\b(affiliate|sponsored\s+post|paid\s+partnership|top\s+\d+\s+best|best\s+\w+\s+to\s+buy|"
    r"buy\s+now|promo\s+code|coupon|discount\s+code|miracle|guaranteed\s+results|"
    r"you\s+won'?t\s+believe|click\s+here|compared\s+by\s+experts|alternatives\s+to|"
    r"pros\s+and\s+cons|ultimate\s+guide|which\s+is\s+better|"
    r"best\s+[a-z0-9\s]{1,25}\s+in\s+20\d{2})\b",
    re.IGNORECASE,
)
_LOW_TRUST_PATH_RE = re.compile(r"/(sponsored|promo|deals?|coupons?|affiliate|advertorial)/", re.IGNORECASE)
_DOCS_PATH_RE = re.compile(
    r"/(docs?|documentation|reference|spec|api|security|legal|statutes?|opinions?|"
    r"papers?|research|pricing|limits|recalls?|notices?|advisories?)/",
    re.IGNORECASE,
)
_AUTHOR_OR_ORG_RE = re.compile(r"\b(by\s+[A-Z][a-z]+\s+[A-Z][a-z]+|published\s+by|author\s*:|department\s+of|university\s+of|institute)\b")


@dataclass(slots=True)
class TrustAssessment:
    """Normalized trust score (`0.0` to `1.0`) with explainable reasons."""

    score: float
    confidence: str  # "low" | "medium" | "high"
    reasons: list[str] = field(default_factory=list)


class TrustScorer:
    """Evaluate source credibility without blindly trusting or distrusting any TLD."""

    def __init__(self, base_score: float = 0.50) -> None:
        self.base_score = base_score

    def score(
        self,
        *,
        url: str,
        title: str = "",
        snippet: str = "",
        published_date: str | None = None,
    ) -> TrustAssessment:
        parsed = urlparse(url)
        domain = (parsed.hostname or "").lower().rstrip(".")
        path = parsed.path or "/"
        text = f"{title} {snippet}".strip()

        score = self.base_score
        reasons: list[str] = []
        signals = 0

        # Domain/path signals (conservative — never jumps to 1.0 from TLD alone).
        if parsed.scheme == "https":
            score += 0.03
        else:
            score -= 0.06
            reasons.append("Served over unencrypted HTTP.")
            signals += 1

        if _STANDARDS_DOMAIN_RE.search(domain):
            score += 0.16
            reasons.append("Recognized standards or regulatory repository signal.")
            signals += 1
        elif domain.endswith(".gov") or domain.endswith(".gov.uk") or ".gov." in domain:
            score += 0.16
            reasons.append("Government domain signal (still requires content verification).")
            signals += 1
        elif domain.endswith(".edu") or domain.endswith(".ac.uk") or ".edu." in domain:
            score += 0.14
            reasons.append("Academic/educational domain signal.")
            signals += 1
        elif domain.startswith("docs.") or domain.startswith("developers.") or domain.startswith("developer."):
            score += 0.14
            reasons.append("Appears to be official technical documentation subdomain.")
            signals += 1
        elif domain.startswith("security.") or domain.startswith("trust.") or domain.startswith("legal."):
            score += 0.12
            reasons.append("Dedicated security/trust/legal subdomain.")
            signals += 1
        elif domain.endswith(".org"):
            score += 0.03
            reasons.append("Organization domain (.org); verify content directly.")

        if _DOCS_PATH_RE.search(path):
            score += 0.07
            reasons.append("URL path indicates documentation, specification, legal, or research content.")
            signals += 1

        if _LOW_TRUST_PATH_RE.search(path):
            score -= 0.20
            reasons.append("URL path indicates promotional, affiliate, or sponsored content.")
            signals += 1

        if _FORUM_UGC_RE.search(path):
            score -= 0.04
            reasons.append("User-generated discussion or forum path; corroborate with primary sources.")
            signals += 1

        if _SECONDARY_SUMMARY_RE.search(text):
            score -= 0.14
            reasons.append("Appears to be a secondary summary, headnote, or syndicated/republished copy.")
            signals += 1

        # Evidence and quality signals: reward real measured data more than bare buzzwords.
        measured_hits = _MEASURED_DATA_RE.findall(text)
        evidence_hits = _PRIMARY_EVIDENCE_RE.findall(text)
        if measured_hits:
            boost = min(0.22, 0.08 * len({h.lower() for h in measured_hits}))
            score += boost
            reasons.append("Contains concrete measured metrics or test results.")
            signals += 1
        if evidence_hits:
            boost = min(0.18, 0.06 * len({h.lower() for h in evidence_hits}))
            score += boost
            reasons.append("Contains primary-source or authoritative evidence indicators.")
            signals += 1
        elif not measured_hits and _BUZZWORD_ONLY_RE.search(text):
            score += 0.02

        if _AUTHOR_OR_ORG_RE.search(text):
            score += 0.05
            reasons.append("Identifies an author or publishing organization.")
            signals += 1

        if published_date:
            score += 0.04
            reasons.append(f"Provides publication date ({published_date}).")
            signals += 1

        low_hits = _LOW_TRUST_TEXT_RE.findall(text)
        if low_hits:
            penalty = min(0.28, 0.10 * len({h.lower() for h in low_hits}))
            score -= penalty
            reasons.append("Contains promotional, affiliate, or listicle language.")
            signals += 1

        if len(snippet.strip()) < 25 and not evidence_hits and not measured_hits:
            score -= 0.04
            reasons.append("Limited snippet evidence available to verify source authority.")

        clamped = round(max(0.05, min(0.95, score)), 4)
        confidence = "high" if signals >= 3 else "medium" if signals >= 1 else "low"
        if not reasons:
            reasons.append("Insufficient credibility signals; assigned neutral baseline trust.")

        return TrustAssessment(score=clamped, confidence=confidence, reasons=reasons)
