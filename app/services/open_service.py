"""Service layer for `POST /open`."""

from __future__ import annotations

import logging

from app.api.schemas import ExtractedContent, OpenRequest, OpenResponse, WarningItem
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
from app.utils.evidence_tracer import trace_event
from app.utils.limits import ENDPOINT_BYTE_LIMITS, fits_byte_limit
from app.utils.page_cache import SQLitePageCache

logger = logging.getLogger("flame.services.open")


def _dedupe_warnings(warnings: list[WarningItem]) -> list[WarningItem]:
    seen: set[tuple[str, str]] = set()
    unique: list[WarningItem] = []
    for w in warnings:
        key = (w.code, w.detail[:300])
        if key not in seen:
            seen.add(key)
            unique.append(WarningItem(code=w.code, detail=w.detail[:300]))
    return unique


class OpenService:
    """Orchestrates slice retrieval (cache-first), security, freshness, and evidence checks."""

    def __init__(
        self,
        fetcher: WebpageFetcher | None = None,
        extractor: ContentExtractor | None = None,
        evidence_verifier: EvidenceVerifier | None = None,
        freshness_checker: FreshnessChecker | None = None,
        security_filter: SecurityFilter | None = None,
        page_cache: SQLitePageCache | None = None,
    ) -> None:
        self.fetcher = fetcher
        self.extractor = extractor
        self.evidence_verifier = evidence_verifier
        self.freshness_checker = freshness_checker
        self.security_filter = security_filter
        self.page_cache = page_cache

    async def open_slice(
        self,
        request: OpenRequest,
        *,
        query: str | None = None,
    ) -> OpenResponse:
        """Return only the requested slice from a webpage URL.

        `query` is optional and never required by the official `agent-search/1`
        `/open` wire schema; when supplied internally, evidence verification
        returns exact grounded quotes via the official `warnings[]` channel.
        """
        extracted: ExtractedContent | None = None

        # Check slice cache first on unauthenticated requests so /inspect -> /open is exact & fast.
        if self.page_cache is not None and self.page_cache.enabled and request.account is None:
            cached = self.page_cache.get_slice(request.url, request.slice_id)
            if cached is not None:
                logger.info("Slice cache hit | url=%s | slice_id=%s", request.url, request.slice_id)
                extracted = ExtractedContent(
                    slice_id=str(cached["slice_id"]),
                    kind=cached["kind"],
                    content=str(cached["content"]),
                    date=cached.get("date"),
                    warnings=[WarningItem.model_validate(w) for w in cached.get("warnings", [])],
                )

        if extracted is None:
            if self.fetcher is None or self.extractor is None:
                raise NotImplementedServiceError("/open is not configured.")
            page = await self.fetcher.fetch(url=request.url, account=request.account)
            extracted = self.extractor.extract_slice(page=page, slice_id=request.slice_id)
            if extracted is None:
                logger.info("Slice not found | url=%s | slice_id=%s", request.url, request.slice_id)
                trace_event(
                    "/open",
                    "slice_not_found",
                    url=request.url,
                    slice_id=request.slice_id,
                    fetch_status=page.status_code,
                )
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
            # Pass optional query when provided; never fabricate a missing query.
            effective_query = query if query else getattr(request, "query", None)
            assessment = self.evidence_verifier.verify(
                url=request.url,
                content=content,
                query=effective_query,
                source_date=date_value,
            )
            warnings.extend(assessment.warnings)
            # Surface grounded quote & trust metadata through warnings[] when a query exists
            # without altering the official OpenResponse schema.
            if effective_query and assessment.supporting_quotes:
                status = getattr(assessment, "status", "supported")
                if status in {"supported", "related_only"}:
                    quote_detail = (
                        f"Evidence ({status}, trust={assessment.trust_score:.2f}): "
                        f"\"{assessment.supporting_quotes[0][:210]}\""
                    )[:300]
                    warnings.append(WarningItem(code="other", detail=quote_detail))
            logger.debug(
                "Evidence verified | url=%s | slice_id=%s | status=%s | trust=%.2f | quotes=%d",
                request.url,
                request.slice_id,
                getattr(assessment, "status", "unknown"),
                assessment.trust_score,
                len(assessment.supporting_quotes),
            )

        deduped_warnings = _dedupe_warnings(warnings)

        # Enforce official 256 KiB cap cleanly by truncating huge single slices with a `partial` warning.
        candidate = OpenResponse(
            slice_id=request.slice_id,
            kind=extracted.kind,
            content=content,
            date=date_value,
            warnings=deduped_warnings,
        )
        if not fits_byte_limit("/open", candidate.model_dump()):
            trunc_warning = WarningItem(
                code="partial",
                detail="Slice content was truncated to fit the 256 KiB contract limit.",
            )
            deduped_warnings = _dedupe_warnings(deduped_warnings + [trunc_warning])
            max_bytes = ENDPOINT_BYTE_LIMITS["/open"] - 16_384
            encoded = content.encode("utf-8", errors="replace")
            truncated = encoded[:max_bytes].decode("utf-8", errors="ignore")
            candidate = OpenResponse(
                slice_id=request.slice_id,
                kind=extracted.kind,
                content=truncated,
                date=date_value,
                warnings=deduped_warnings,
            )
            if not fits_byte_limit("/open", candidate.model_dump()):
                raise ServiceError(
                    code="internal",
                    message="/open response exceeded the 256 KiB contract limit.",
                    status_code=500,
                )

        trace_event(
            "/open",
            "completed",
            url=request.url,
            slice_id=request.slice_id,
            kind=extracted.kind,
            content_chars=len(candidate.content),
            warnings=[w.code for w in candidate.warnings],
        )
        return candidate
