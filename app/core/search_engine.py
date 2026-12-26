"""Source discovery interface (benchmark `source.search_url` and web search)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from app.api.schemas import AccountCredentials, SourceHint
from app.core.query_processor import ProcessedQuery


@dataclass(slots=True)
class CandidateDocument:
    """Unranked source candidate returned by a discovery backend."""

    url: str
    title: str
    snippet: str = ""
    published_date: str | None = None
    origin: str = "unknown"


class SearchEngine(Protocol):
    """Contract for discovering candidate URLs for a processed query."""

    async def search(
        self,
        processed_query: ProcessedQuery,
        source: SourceHint | None = None,
        account: AccountCredentials | None = None,
        limit: int = 20,
    ) -> list[CandidateDocument]:
        """Discover candidate web sources without logging `account`."""
        ...
