"""Evidence grounding, quote verification, and internal conflict detection."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Literal, Protocol

from app.api.schemas import WarningItem
from app.core.freshness_checker import extract_iso_date
from app.core.trust_scorer import TrustScorer

VerificationStatus = Literal[
    "supported",
    "related_only",
    "missing_evidence",
    "contradictory",
    "unqueried",
]

_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+|\n+")
_TOKEN_RE = re.compile(r"[A-Za-z0-9§]{2,}")
_STOPWORDS = frozenset(
    {
        "the", "and", "for", "with", "that", "this", "from", "are", "was", "were",
        "has", "have", "had", "not", "but", "can", "may", "will", "what", "when",
        "where", "which", "who", "how", "does", "did", "per", "into", "about",
    }
)
_STRUCTURED_EVIDENCE_RE = re.compile(
    r"(?:[$€£]\s?\d|\d+(?:\.\d+)?\s*(?:%|ms|mb|gb|kb|req/s|rps|jobs?/day|jobs?/s|p95|p99|weeks?|days?|months?)|"
    r"\b(?:lot|batch)\s+[A-Z0-9\-]+|\b\d+\s+F\.\s*(?:2d|3d|4th)\s+\d+|\b\d+\s+U\.S\.\s+\d+|"
    r"\b(?:held\s+that|holding|concluded\s+that|effective\s+date|recalled|reason)\b)",
    re.IGNORECASE,
)
_NUM_WITH_UNIT_RE = re.compile(
    r"([$€£]\s?\d+(?:,\d{3})*(?:\.\d+)?|\b\d+(?:\.\d+)?\s*(?:%|ms|mb|gb|kb|weeks?|days?|months?|years?|req/s|rps|jobs?/day)\b)",
    re.IGNORECASE,
)
_NEGATION_RE = re.compile(r"\b(no|not|never|none|without|cannot|doesn't|does\s+not|did\s+not|denied|rejected|neither)\b", re.IGNORECASE)
_LEGAL_HOLDING_RE = re.compile(
    r"\b(?:we\s+(?:hold|conclude|find|decline\s+to|reject|affirm|reverse|vacate)|"
    r"this\s+court\s+(?:holds?|concludes?|finds?|declines?\s+to|rejects?)|"
    r"held\s+that|it\s+is\s+settled\s+that|therefore,?\s+we\s+hold)\b",
    re.IGNORECASE,
)
_PARTY_ARGUMENT_RE = re.compile(
    r"\b(?:appellant|appellee|petitioner|respondent|plaintiff|defendant|counsel|government|agency)\s+"
    r"(?:argues?|argued|contends?|contended|claims?|claimed|asserts?|asserted|alleges?|alleged|submits?|submitted)\b",
    re.IGNORECASE,
)
_NEGATIVE_HOLDING_RE = re.compile(
    r"\b(?:no\s+(?:constitutional|statutory|private)\s+right|"
    r"does\s+not\s+(?:give|grant|guarantee|create|establish|provide|require)|"
    r"decline\s+to\s+(?:recognize|hold|extend|adopt)|"
    r"reject(?:s|ed)?\s+(?:the|this)\s+(?:argument|claim|contention)|"
    r"not\s+entitled\s+to)\b",
    re.IGNORECASE,
)


def _content_tokens(text: str) -> set[str]:
    return {
        t.lower()
        for t in _TOKEN_RE.findall(text or "")
        if len(t) >= 3 and t.lower() not in _STOPWORDS and not t.isdigit()
    }


def _normalize_numeric_token(raw: str) -> tuple[str, str]:
    cleaned = re.sub(r"[\s,]+", "", raw.lower())
    m = re.match(r"([$€£]?)(\d+(?:\.\d+)?)([a-z/%]*)", cleaned)
    if not m:
        return (cleaned, "")
    prefix, value, suffix = m.groups()
    unit = prefix or suffix.rstrip("s")
    return (unit, value)


def _detect_internal_conflicts(sentences: list[str]) -> list[str]:
    """Detect subject-scoped numeric or date conflicts across sentences in one slice."""
    conflicts: list[str] = []
    # Track (unit -> [(value, tokens, snippet)]) and dates [(iso_date, tokens)].
    nums_by_unit: dict[str, list[tuple[str, set[str]]]] = {}
    dates_seen: list[tuple[str, set[str]]] = []

    for sent in sentences:
        toks = _content_tokens(sent)
        if len(toks) < 2:
            continue
        for raw_num in _NUM_WITH_UNIT_RE.findall(sent):
            unit, val = _normalize_numeric_token(raw_num)
            if not unit:
                continue
            existing = nums_by_unit.setdefault(unit, [])
            for prev_val, prev_toks in existing:
                # Require >= 2 shared subject tokens so e.g. "$5 minimum" vs "$0.30/M" don't collide.
                if prev_val != val and len(toks & prev_toks) >= 2:
                    msg = f"numeric_conflict({unit}:{prev_val}_vs_{val})"
                    if msg not in conflicts:
                        conflicts.append(msg)
            existing.append((val, toks))

        iso = extract_iso_date(sent)
        if iso:
            for prev_date, prev_toks in dates_seen:
                if prev_date != iso and len(toks & prev_toks) >= 3:
                    # Only flag when both sentences appear to assert the same fact (no amend/suspend cue).
                    if not re.search(r"\b(amend|supersed|suspend|repeal|previously|formerly|effective|until|after|before)\b", sent, re.I):
                        msg = f"date_conflict({prev_date}_vs_{iso})"
                        if msg not in conflicts:
                            conflicts.append(msg)
            dates_seen.append((iso, toks))

    return conflicts[:3]


@dataclass(slots=True)
class EvidenceAssessment:
    """Grounded verification outcome produced by `DefaultEvidenceVerifier`."""

    trust_score: float
    supporting_quotes: list[str] = field(default_factory=list)
    status: VerificationStatus = "unqueried"
    conflicts: list[str] = field(default_factory=list)
    summary: str = ""
    warnings: list[WarningItem] = field(default_factory=list)


class EvidenceVerifier(Protocol):
    """Contract for grounding extracted slices and assessing source authority."""

    def verify(self, url: str, content: str, query: str | None = None) -> EvidenceAssessment:
        """Evaluate credibility and extract supporting evidence metadata."""
        ...


class DefaultEvidenceVerifier:
    """Deterministic, LLM-free evidence verifier with exact substring quote guarantees."""

    def __init__(self, trust_scorer: TrustScorer | None = None) -> None:
        self.trust_scorer = trust_scorer or TrustScorer()

    def verify(self, url: str, content: str, query: str | None = None) -> EvidenceAssessment:
        if not content or not content.strip():
            return EvidenceAssessment(
                trust_score=0.0,
                supporting_quotes=[],
                status="missing_evidence",
                conflicts=[],
                summary="No text content available to verify.",
                warnings=[WarningItem(code="partial", detail="Requested slice contains no text content.")],
            )

        trust = self.trust_scorer.score(url=url, snippet=content[:500])
        raw_sentences = [s.strip() for s in _SENTENCE_SPLIT_RE.split(content) if s.strip()]
        conflicts = _detect_internal_conflicts(raw_sentences)
        warnings: list[WarningItem] = []

        if conflicts:
            warnings.append(
                WarningItem(
                    code="other",
                    detail=f"Possible conflicting values within slice: {', '.join(conflicts)}.",
                )
            )

        if not query or not query.strip():
            # Keep trust_score and any internal conflict warning without inventing a query.
            return EvidenceAssessment(
                trust_score=trust.score,
                supporting_quotes=[],
                status="contradictory" if conflicts else "unqueried",
                conflicts=conflicts,
                summary=(
                    f"Conflicting details detected ({', '.join(conflicts)})."
                    if conflicts
                    else f"Trust baseline {trust.score:.2f} (no query provided for claim grounding)."
                ),
                warnings=warnings,
            )

        q_tokens = _content_tokens(query)
        q_has_neg = bool(_NEGATION_RE.search(query))
        scored: list[tuple[float, int, str]] = []

        for sent in raw_sentences:
            if len(sent) < 12 or sent not in content:
                continue
            s_tokens = _content_tokens(sent)
            overlap_tokens = q_tokens & s_tokens
            if not overlap_tokens:
                continue
            overlap = len(overlap_tokens)
            # Keep exact substring of retrieved content (trim cleanly to <= 300 chars if needed).
            quote = sent if len(sent) <= 280 else sent[:280].rsplit(" ", 1)[0]
            if quote not in content:
                quote = sent[:280]
            struct_bonus = 0.75 if _STRUCTURED_EVIDENCE_RE.search(sent) else 0.0
            # Prefer judicial holding sentences over party-argument framing when both match.
            legal_adj = 0.0
            if _LEGAL_HOLDING_RE.search(sent):
                legal_adj += 1.25
            elif _PARTY_ARGUMENT_RE.search(sent):
                legal_adj -= 0.85
            scored.append((overlap + struct_bonus + legal_adj, overlap, quote))

        scored.sort(key=lambda item: (-item[0], -item[1], item[2]))
        quotes = [q for _, _, q in scored[:3]]
        best_overlap = scored[0][1] if scored else 0
        coverage = (best_overlap / max(len(q_tokens), 1)) if q_tokens else 0.0

        # Check explicit polarity tension between query and strongest matching sentence.
        # A judicial negative/limiting holding directly answers an affirmative query; keep
        # it as supported with a [limiting/negative holding] qualifier rather than flagging
        # it as an internal contradiction.
        is_negative_holding = bool(
            quotes and _LEGAL_HOLDING_RE.search(quotes[0]) and _NEGATIVE_HOLDING_RE.search(quotes[0])
        )
        polarity_conflict = False
        if quotes and best_overlap >= 2 and not is_negative_holding:
            top_has_neg = bool(_NEGATION_RE.search(quotes[0]))
            if top_has_neg != q_has_neg and re.search(r"\b(recall(?:ed)?|right|supported|allow(?:ed)?|required|prohibited)\b", query, re.I):
                polarity_conflict = True
                conflicts.append("polarity_tension")

        if conflicts:
            status: VerificationStatus = "contradictory"
            summary = f"Conflicting evidence signals ({', '.join(conflicts[:2])})."
            if polarity_conflict:
                warnings.append(
                    WarningItem(
                        code="other",
                        detail=f"Evidence shows polarity tension against query; inspect quote: \"{quotes[0][:180]}\"",
                    )
                )
        elif not quotes:
            status = "missing_evidence"
            # Missing evidence is NOT proof that a claim is false.
            summary = "No directly matching evidence found in this slice (absence does not prove falsehood)."
            warnings.append(
                WarningItem(
                    code="other",
                    detail=summary,
                )
            )
        elif coverage >= 0.5 or (best_overlap >= 2 and _STRUCTURED_EVIDENCE_RE.search(quotes[0])):
            status = "supported"
            qualifier = " [limiting/negative holding]" if _NEGATIVE_HOLDING_RE.search(quotes[0]) else ""
            summary = f"Supported by quote{qualifier} (trust={trust.score:.2f}): \"{quotes[0][:160]}\""
        else:
            status = "related_only"
            summary = f"Related text found, not conclusive verification (trust={trust.score:.2f})."

        return EvidenceAssessment(
            trust_score=trust.score,
            supporting_quotes=quotes,
            status=status,
            conflicts=conflicts,
            summary=summary[:300],
            warnings=warnings,
        )
