"""Ranking and trust/freshness scoring interface."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from app.core.query_processor import ProcessedQuery
from app.core.search_engine import CandidateDocument


@dataclass(slots=True)
class RankedDocument:
    """Candidate source scored and explained for `/find` output."""

    url: str
    title: str
    date: str | None
    trust: float
    why: str
    score: float


class RankingEngine(Protocol):
    """Contract for ranking candidate sources by relevance, role, trust, and freshness."""

    def rank(
        self,
        processed_query: ProcessedQuery,
        candidates: list[CandidateDocument],
        limit: int = 10,
    ) -> list[RankedDocument]:
        """Return up to `limit` candidates ordered best-first."""
        ...
