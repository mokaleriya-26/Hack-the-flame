"""HTTP-first webpage and document fetching interface."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from app.api.schemas import AccountCredentials


@dataclass(slots=True)
class FetchedPage:
    """Raw fetched response payload and metadata (never logged in full)."""

    url: str
    final_url: str
    status_code: int
    content_type: str
    body: bytes
    encoding: str = "utf-8"
    from_cache: bool = False
    requires_browser: bool = False
    login_detected: bool = False


class WebpageFetcher(Protocol):
    """Contract for fetching static HTTP(S) pages and documents safely."""

    async def fetch(
        self,
        url: str,
        account: AccountCredentials | None = None,
        timeout_seconds: float | None = None,
    ) -> FetchedPage:
        """Fetch a URL using HTTP-first strategy without logging `account`."""
        ...
