"""Service layer for `POST /open`."""

from __future__ import annotations

from app.api.schemas import OpenRequest, OpenResponse
from app.core.content_extractor import ContentExtractor
from app.core.evidence_verifier import EvidenceVerifier
from app.core.freshness_checker import FreshnessChecker
from app.core.security_filter import SecurityFilter
from app.core.webpage_fetcher import WebpageFetcher
from app.services.exceptions import (
    NotImplementedServiceError,
    ServiceError,
    SliceNotFoundError,
)
from app.utils.limits import fits_byte_limit


class OpenService:
    """Orchestrates slice retrieval, verification, freshness, and security checks."""

    def __init__(
        self,
        fetcher: WebpageFetcher | None = None,
        extractor: ContentExtractor | None = None,
        evidence_verifier: EvidenceVerifier | None = None,
        freshness_checker: FreshnessChecker | None = None,
        security_filter: SecurityFilter | None = None,
    ) -> None:
        self.fetcher = fetcher
        self.extractor = extractor
        self.evidence_verifier = evidence_verifier
        self.freshness_checker = freshness_checker
        self.security_filter = security_filter

    async def open_slice(self, request: OpenRequest) -> OpenResponse:
        """Return only the requested slice from a webpage URL.

        Phase 2 raises `NotImplementedServiceError` (HTTP 501 `unsupported`)
        until fetching and slice extraction are implemented in later phases.
        """
        if self.fetcher is None or self.extractor is None:
            raise NotImplementedServiceError(
                "/open is not implemented yet (Phase 2 API foundation)."
            )

        page = await self.fetcher.fetch(url=request.url, account=request.account)
        extracted = self.extractor.extract_slice(page=page, slice_id=request.slice_id)
        if extracted is None:
            raise SliceNotFoundError(request.slice_id)

        content = extracted.content
        date_value = extracted.date
        warnings = list(extracted.warnings)

        if self.security_filter is not None:
            scan = self.security_filter.scan(content, source_url=request.url)
            content = scan.sanitized_text
            warnings.extend(scan.warnings)

        if self.freshness_checker is not None:
            freshness = self.freshness_checker.assess(content=content, declared_date=date_value)
            date_value = freshness.effective_date
            warnings.extend(freshness.warnings)

        if self.evidence_verifier is not None:
            assessment = self.evidence_verifier.verify(url=request.url, content=content)
            warnings.extend(assessment.warnings)

        response = OpenResponse(
            slice_id=request.slice_id,
            kind=extracted.kind,
            content=content,
            date=date_value,
            warnings=warnings,
        )
        if not fits_byte_limit("/open", response.model_dump()):
            raise ServiceError(
                code="internal",
                message="/open response exceeded the 256 KiB contract limit.",
                status_code=500,
            )
        return response
