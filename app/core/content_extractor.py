"""Structured HTML, table, chart, and PDF slicing interface."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol

from app.api.schemas import (
    ExtractedContent,
    PageOutline,
    SliceKind,
    WarningItem,
)
from app.core.webpage_fetcher import FetchedPage


@dataclass(slots=True)
class ExtractedSlice:
    """Internal addressable slice holding content prior to response shaping."""

    slice_id: str
    kind: SliceKind
    title: str
    content: str
    tokens: int
    date: str | None = None
    warnings: list[WarningItem] = field(default_factory=list)


class ContentExtractor(Protocol):
    """Contract for turning raw HTML/PDF/text into compact addressable slices."""

    def build_outline(self, page: FetchedPage, query: str) -> PageOutline:
        """Extract up to 200 addressable slices relevant to `query`."""
        ...

    def extract_slice(self, page: FetchedPage, slice_id: str) -> ExtractedContent | None:
        """Return the requested slice by ID, or `None` if it does not exist."""
        ...
