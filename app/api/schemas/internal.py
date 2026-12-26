"""Internal architecture DTOs used between services and core modules.

These models are NOT exposed directly as wire-level responses; routes always
return the official `agent-search/1` schemas from `contract.py`.
"""

from __future__ import annotations

from pydantic import BaseModel, Field

from app.api.schemas.contract import SliceKind, SliceSummary, WarningItem


class SourceMetadata(BaseModel):
    """Provenance and freshness metadata attached to extracted content."""

    url: str
    title: str | None = None
    published_date: str | None = None
    content_type: str | None = None
    status_code: int | None = None
    used_browser: bool = False
    from_cache: bool = False


class PageOutline(BaseModel):
    """Internal representation of an inspected page before wire serialization."""

    url: str
    slices: list[SliceSummary] = Field(default_factory=list)
    warnings: list[WarningItem] = Field(default_factory=list)
    metadata: SourceMetadata | None = None


class ExtractedContent(BaseModel):
    """Internal representation of a single extracted slice with metadata."""

    slice_id: str
    kind: SliceKind
    content: str
    date: str | None = None
    warnings: list[WarningItem] = Field(default_factory=list)
    metadata: SourceMetadata | None = None
