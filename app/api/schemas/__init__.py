"""Pydantic schemas matching the official agent-search/1 benchmark contract."""

from app.api.schemas.contract import (
    CONTRACT_VERSION,
    AccountCredentials,
    ErrorCode,
    ErrorDetail,
    ErrorResponse,
    FindRequest,
    FindResponse,
    FindResult,
    FreshnessFilter,
    HealthResponse,
    InspectRequest,
    InspectResponse,
    OpenRequest,
    OpenResponse,
    SliceKind,
    SliceSummary,
    SourceHint,
    WarningCode,
    WarningItem,
)
from app.api.schemas.internal import (
    ExtractedContent,
    PageOutline,
    SourceMetadata,
)

# Convenience aliases matching Phase 2 conceptual names (same underlying classes)
SearchResult = FindResult
PageSection = SliceSummary
PageWarning = WarningItem
APIError = ErrorResponse

__all__ = [
    "APIError",
    "CONTRACT_VERSION",
    "AccountCredentials",
    "ErrorCode",
    "ErrorDetail",
    "ErrorResponse",
    "ExtractedContent",
    "FindRequest",
    "FindResponse",
    "FindResult",
    "FreshnessFilter",
    "HealthResponse",
    "InspectRequest",
    "InspectResponse",
    "OpenRequest",
    "OpenResponse",
    "PageOutline",
    "PageSection",
    "PageWarning",
    "SearchResult",
    "SliceKind",
    "SliceSummary",
    "SourceHint",
    "SourceMetadata",
    "WarningCode",
    "WarningItem",
]
