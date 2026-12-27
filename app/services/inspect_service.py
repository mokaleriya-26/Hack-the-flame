"""Service layer for `POST /inspect`."""

from __future__ import annotations

from app.api.schemas import InspectRequest, InspectResponse, SliceSummary, WarningItem
from app.core.content_extractor import ContentExtractor, StructuredContentExtractor
from app.core.security_filter import SecurityFilter
from app.core.version_tracker import PageVersionTracker
from app.core.webpage_fetcher import WebpageFetcher
from app.services.exceptions import NotImplementedServiceError, ServiceError
from app.utils.evidence_tracer import trace_event
from app.utils.limits import fits_byte_limit
from app.utils.page_cache import SQLitePageCache


def _dedupe_warnings(warnings: list[WarningItem]) -> list[WarningItem]:
    seen: set[tuple[str, str]] = set()
    unique: list[WarningItem] = []
    for w in warnings:
        key = (w.code, w.detail[:300])
        if key not in seen:
            seen.add(key)
            unique.append(WarningItem(code=w.code, detail=w.detail[:300]))
    return unique


class InspectService:
    """Orchestrates safe fetching, security scanning, version tracking, slicing, and caching."""

    def __init__(
        self,
        fetcher: WebpageFetcher | None = None,
        extractor: ContentExtractor | None = None,
        security_filter: SecurityFilter | None = None,
        page_cache: SQLitePageCache | None = None,
        version_tracker: PageVersionTracker | None = None,
        max_slices: int = 200,
        compact_outline_limit: int = 12,
    ) -> None:
        self.fetcher = fetcher
        self.extractor = extractor
        self.security_filter = security_filter
        self.page_cache = page_cache
        self.version_tracker = version_tracker
        self.max_slices = max_slices
        self.compact_outline_limit = max(1, min(compact_outline_limit, max_slices))

    async def inspect(self, request: InspectRequest) -> InspectResponse:
        """Inspect a webpage URL and return compact, query-ranked slices."""
        if self.fetcher is None or self.extractor is None:
            raise NotImplementedServiceError(
                "/inspect is not configured."
            )

        try:
            page = await self.fetcher.fetch(url=request.url, account=request.account)
        except ServiceError as exc:
            trace_event(
                "/inspect",
                "fetch_failed",
                url=request.url,
                query=request.query,
                status_code=exc.status_code,
                failure_reason=exc.message,
            )
            if self.version_tracker is not None and request.account is None:
                # Preserve prior snapshot without overwriting it with empty content.
                self.version_tracker.record_unavailable(request.url, reason=exc.message)
            raise

        challenge_kind = getattr(page, "challenge_kind", None)
        if challenge_kind in {"cloudflare_challenge", "soft_error_page"} or (
            page.status_code in {401, 403} and len(page.body) < 12_000 and challenge_kind is not None
        ):
            blocked_warnings = _dedupe_warnings(
                [
                    WarningItem(
                        code="login_required",
                        detail=f"Blocked by target site anti-bot challenge or error interstitial ({challenge_kind}).",
                    ),
                    WarningItem(
                        code="partial",
                        detail="No extractable content returned due to target site challenge/restriction.",
                    ),
                ]
            )
            trace_event(
                "/inspect",
                "blocked_challenge",
                url=request.url,
                query=request.query,
                fetch_status=page.status_code,
                challenge_kind=challenge_kind,
                warnings=[w.code for w in blocked_warnings],
            )
            return InspectResponse(outline=[], warnings=blocked_warnings)

        version_warnings: list[WarningItem] = []

        # Extract once and reuse for both slice caching and query-ranked outline generation.
        if isinstance(self.extractor, StructuredContentExtractor):
            all_slices, page_warnings, meta = self.extractor.extract_all(page)
            forbids_shared = bool(getattr(page, "forbids_shared_cache", False))
            page_cacheable = bool(getattr(page, "cacheable", True))
            slice_cacheable = (
                self.page_cache is not None
                and self.page_cache.enabled
                and request.account is None
                and not page.login_detected
                and not forbids_shared
            )
            if slice_cacheable:
                serialized_warnings = [w.model_dump() for w in page_warnings]
                # Store page-level warnings once (not duplicated onto every slice row).
                self.page_cache.set_page_warnings(request.url, serialized_warnings)
                self.page_cache.set_slices(
                    request.url,
                    [
                        {
                            "slice_id": s.slice_id,
                            "kind": s.kind,
                            "title": s.title,
                            "content": s.content,
                            "tokens": s.tokens,
                            "date": s.date or meta.published_date,
                            "warnings": [w.model_dump() for w in s.warnings],
                        }
                        for s in all_slices
                    ],
                )
            if (
                self.version_tracker is not None
                and request.account is None
                and not page.login_detected
                and page_cacheable
                and all_slices
            ):
                snapshot_text = "\n\n".join(f"## {s.title}\n{s.content}" for s in all_slices)
                ver = self.version_tracker.record_observation(
                    request.url,
                    snapshot_text,
                    metadata={
                        "title": meta.title,
                        "published_date": meta.published_date,
                        "content_type": meta.content_type,
                        "status_code": meta.status_code,
                    },
                    is_authenticated=False,
                )
                version_warnings.extend(ver.warnings)

            slices = self.extractor.rank_slices(
                all_slices,
                request.query,
                max_outline=self.compact_outline_limit,
                compact=True,
            )[: self.max_slices]
            warnings = list(page_warnings) + version_warnings
        else:
            outline = self.extractor.build_outline(page=page, query=request.query)
            slices = list(outline.slices[: self.max_slices])
            warnings = list(outline.warnings)

        if self.security_filter is not None and slices:
            titles_text = "\n".join(item.title for item in slices)
            scan = self.security_filter.scan(titles_text, source_url=request.url)
            warnings.extend(scan.warnings)

        if not slices and not warnings:
            warnings.append(WarningItem(code="other", detail="No extractable content sections found on page."))

        deduped_warnings = _dedupe_warnings(warnings)

        # Guarantee strict 64 KiB contract cap by dropping lowest-ranked trailing slices.
        while slices and not fits_byte_limit(
            "/inspect",
            {"outline": [s.model_dump() for s in slices], "warnings": [w.model_dump() for w in deduped_warnings]},
        ):
            slices.pop()

        response = InspectResponse(outline=slices, warnings=deduped_warnings)
        if not fits_byte_limit("/inspect", response.model_dump()):
            raise ServiceError(
                code="internal",
                message="/inspect response exceeded the 64 KiB contract limit.",
                status_code=500,
            )
        trace_event(
            "/inspect",
            "completed",
            url=request.url,
            query=request.query,
            fetch_status=page.status_code,
            from_cache=page.from_cache,
            used_browser=page.used_browser,
            selected_slices=[
                {"slice_id": s.slice_id, "kind": s.kind, "title": s.title[:80], "tokens": s.tokens}
                for s in slices
            ],
            warnings=[w.code for w in deduped_warnings],
        )
        return response
