"""Query normalization and role/intent preparation interface."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Protocol

_WS_RE = re.compile(r"\s+")


@dataclass(slots=True)
class ProcessedQuery:
    """Normalized query representation passed to discovery and ranking stages."""

    raw_query: str
    normalized_query: str
    role: str | None = None
    max_age_days: int | None = None
    expanded_terms: list[str] = field(default_factory=list)


class QueryProcessor(Protocol):
    """Contract for preparing an incoming `/find` query for retrieval."""

    def process(
        self,
        query: str,
        role: str | None = None,
        max_age_days: int | None = None,
    ) -> ProcessedQuery:
        """Normalize and optionally expand a search query."""
        ...


class BasicQueryProcessor:
    """Deterministic Phase 2 query normalizer (whitespace & casing only)."""

    def process(
        self,
        query: str,
        role: str | None = None,
        max_age_days: int | None = None,
    ) -> ProcessedQuery:
        cleaned = _WS_RE.sub(" ", query).strip()
        cleaned_role = _WS_RE.sub(" ", role).strip() if role else None
        return ProcessedQuery(
            raw_query=query,
            normalized_query=cleaned,
            role=cleaned_role or None,
            max_age_days=max_age_days,
        )
