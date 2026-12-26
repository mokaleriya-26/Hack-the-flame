"""Document date extraction and temporal/freshness evaluation interface."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Protocol

from app.api.schemas import WarningItem


@dataclass(slots=True)
class FreshnessAssessment:
    """Date and staleness determination for a source or slice."""

    effective_date: str | None = None  # YYYY-MM-DD
    is_outdated: bool = False
    warnings: list[WarningItem] = field(default_factory=list)


class FreshnessChecker(Protocol):
    """Contract for detecting publication/effective dates and outdated content."""

    def assess(
        self,
        content: str,
        declared_date: str | None = None,
        max_age_days: int | None = None,
        reference_date: date | None = None,
    ) -> FreshnessAssessment:
        """Extract/validate an ISO date and flag stale or superseded information."""
        ...
