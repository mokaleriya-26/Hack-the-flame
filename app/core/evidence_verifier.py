"""Evidence grounding and source credibility verification."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Protocol

from app.api.schemas import WarningItem
from app.core.trust_scorer import TrustScorer

_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+")
_TOKEN_RE = re.compile(r"[A-Za-z0-9]{3,}")


@dataclass(slots=True)
class EvidenceAssessment:
    """Result of verifying whether extracted content backs a claim or query."""

    trust_score: float
    supporting_quotes: list[str] = field(default_factory=list)
    warnings: list[WarningItem] = field(default_factory=list)


class EvidenceVerifier(Protocol):
    """Contract for grounding extracted slices and assessing source authority."""

    def verify(self, url: str, content: str, query: str | None = None) -> EvidenceAssessment:
        """Evaluate credibility and extract supporting evidence metadata."""
        ...


class DefaultEvidenceVerifier:
    """Lightweight deterministic evidence verifier using `TrustScorer` and sentence matching."""

    def __init__(self, trust_scorer: TrustScorer | None = None) -> None:
        self.trust_scorer = trust_scorer or TrustScorer()

    def verify(self, url: str, content: str, query: str | None = None) -> EvidenceAssessment:
        if not content or not content.strip():
            return EvidenceAssessment(
                trust_score=0.0,
                supporting_quotes=[],
                warnings=[WarningItem(code="partial", detail="Requested slice contains no text content.")],
            )

        trust = self.trust_scorer.score(url=url, snippet=content[:500])
        quotes: list[str] = []

        if query:
            q_tokens = {t.lower() for t in _TOKEN_RE.findall(query)}
            if q_tokens:
                scored: list[tuple[int, str]] = []
                for sentence in _SENTENCE_SPLIT_RE.split(content.strip()):
                    clean = sentence.strip()
                    if len(clean) < 15:
                        continue
                    s_tokens = {t.lower() for t in _TOKEN_RE.findall(clean)}
                    overlap = len(q_tokens & s_tokens)
                    if overlap > 0:
                        scored.append((overlap, clean[:280]))
                scored.sort(key=lambda pair: -pair[0])
                quotes = [text for _, text in scored[:3]]

        return EvidenceAssessment(
            trust_score=trust.score,
            supporting_quotes=quotes,
            warnings=[],
        )
