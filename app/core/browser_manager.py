"""Headless browser fallback interface for JavaScript-rendered and auth pages."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from app.api.schemas import AccountCredentials


@dataclass(slots=True)
class BrowserRenderResult:
    """Rendered DOM snapshot produced by a headless browser session."""

    url: str
    final_url: str
    html: str
    status_code: int | None = None
    login_detected: bool = False
    truncated: bool = False


class BrowserManager(Protocol):
    """Contract for cross-platform Playwright-based dynamic rendering fallback."""

    async def render(
        self,
        url: str,
        account: AccountCredentials | None = None,
        timeout_seconds: float | None = None,
    ) -> BrowserRenderResult:
        """Render a dynamic webpage only when HTTP fetching is insufficient."""
        ...

    async def close(self) -> None:
        """Release browser processes cleanly on Windows and macOS."""
        ...
