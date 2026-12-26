"""Service layer for `POST /inspect`."""

from __future__ import annotations

from app.api.schemas import InspectRequest, InspectResponse
from app.core.content_extractor import ContentExtractor
from app.core.security_filter import SecurityFilter
from app.core.webpage_fetcher import WebpageFetcher
from app.services.exceptions import NotImplementedServiceError, ServiceError
from app.utils.limits import fits_byte_limit


class InspectService:
    """Orchestrates fetching, security scanning, and outline slicing."""

    def __init__(
        self,
        fetcher: WebpageFetcher | None = None,
        extractor: ContentExtractor | None = None,
        security_filter: SecurityFilter | None = None,
        max_slices: int = 200,
    ) -> None:
        self.fetcher = fetcher
        self.extractor = extractor
        self.security_filter = security_filter
        self.max_slices = max_slices

    async def inspect(self, request: InspectRequest) -> InspectResponse:
        """Inspect a webpage URL and return an addressable outline.

        Phase 2 raises `NotImplementedServiceError` (HTTP 501 `unsupported`)
        until webpage fetching and slicing are implemented in later phases.
        """
        if self.fetcher is None or self.extractor is None:
            raise NotImplementedServiceError(
                "/inspect is not implemented yet (Phase 2 API foundation)."
            )

        page = await self.fetcher.fetch(url=request.url, account=request.account)
        outline = self.extractor.build_outline(page=page, query=request.query)
        warnings = list(outline.warnings)

        if self.security_filter is not None:
            titles_text = "\n".join(item.title for item in outline.slices[: self.max_slices])
            scan = self.security_filter.scan(titles_text, source_url=request.url)
            warnings.extend(scan.warnings)

        response = InspectResponse(
            outline=outline.slices[: self.max_slices],
            warnings=warnings,
        )
        if not fits_byte_limit("/inspect", response.model_dump()):
            raise ServiceError(
                code="internal",
                message="/inspect response exceeded the 64 KiB contract limit.",
                status_code=500,
            )
        return response
