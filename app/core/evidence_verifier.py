"""Evidence grounding and source credibility verification interface."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol

from app.api.schemas import WarningItem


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
