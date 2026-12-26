"""Service layer for `POST /find`."""

from __future__ import annotations

from app.api.schemas import FindRequest, FindResponse, FindResult
from app.core.query_processor import BasicQueryProcessor, QueryProcessor
from app.core.ranking_engine import RankingEngine
from app.core.search_engine import SearchEngine
from app.services.exceptions import NotImplementedServiceError, ServiceError
from app.utils.limits import fits_byte_limit


class FindService:
    """Orchestrates query processing, source discovery, and result ranking."""

    def __init__(
        self,
        query_processor: QueryProcessor | None = None,
        search_engine: SearchEngine | None = None,
        ranking_engine: RankingEngine | None = None,
        max_results: int = 10,
    ) -> None:
        self.query_processor = query_processor or BasicQueryProcessor()
        self.search_engine = search_engine
        self.ranking_engine = ranking_engine
        self.max_results = max_results

    async def find(self, request: FindRequest) -> FindResponse:
        """Process a `/find` request and return ranked sources.

        Phase 2 raises `NotImplementedServiceError` (HTTP 501 `unsupported`)
        until a discovery backend and ranking engine are wired in Phase 3.
        """
        max_age_days = request.freshness.max_age_days if request.freshness else None
        processed = self.query_processor.process(
            query=request.query,
            role=request.role,
            max_age_days=max_age_days,
        )

        if self.search_engine is None or self.ranking_engine is None:
            raise NotImplementedServiceError(
                "/find is not implemented yet (Phase 2 API foundation)."
            )

        candidates = await self.search_engine.search(
            processed_query=processed,
            source=request.source,
            account=request.account,
            limit=max(self.max_results * 2, 20),
        )
        ranked = self.ranking_engine.rank(
            processed_query=processed,
            candidates=candidates,
            limit=self.max_results,
        )
        results = [
            FindResult(
                url=item.url,
                title=item.title,
                date=item.date,
                trust=item.trust,
                why=item.why[:300],
            )
            for item in ranked[: self.max_results]
        ]
        response = FindResponse(results=results)
        if not fits_byte_limit("/find", response.model_dump()):
            raise ServiceError(
                code="internal",
                message="/find response exceeded the 64 KiB contract limit.",
                status_code=500,
            )
        return response
