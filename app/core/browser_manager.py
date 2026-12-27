"""Headless browser fallback interface and optional Playwright implementation."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from typing import Protocol
from urllib.parse import urlparse

from app.api.schemas import AccountCredentials
from app.utils.safe_http import validate_public_url
from app.utils.url_utils import url_origin

logger = logging.getLogger("flame.browser")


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
        extra_cookie_header: str | None = None,
    ) -> BrowserRenderResult:
        """Render a dynamic webpage only when HTTP fetching is insufficient."""
        ...

    async def close(self) -> None:
        """Release browser processes cleanly on Windows and macOS."""
        ...


def is_playwright_available() -> bool:
    """Return True when the optional `playwright` package is importable."""
    try:
        import playwright.async_api  # noqa: F401

        return True
    except ImportError:
        return False


class PlaywrightBrowserManager:
    """Optional cross-platform Playwright renderer (lazy-imported only when enabled)."""

    def __init__(
        self,
        *,
        timeout_seconds: float = 15.0,
        max_html_bytes: int = 2_097_152,
        allow_private: bool = False,
        user_agent: str = "FlameAgentSearch/0.1",
        max_concurrent: int = 2,
    ) -> None:
        self.timeout_seconds = timeout_seconds
        self.max_html_bytes = max_html_bytes
        self.allow_private = allow_private
        self.user_agent = user_agent
        self._semaphore = asyncio.Semaphore(max(1, max_concurrent))

    async def render(
        self,
        url: str,
        account: AccountCredentials | None = None,
        timeout_seconds: float | None = None,
        extra_cookie_header: str | None = None,
    ) -> BrowserRenderResult:
        safe_url = validate_public_url(url, resolve_dns=not self.allow_private, allow_private=self.allow_private)
        try:
            from playwright.async_api import async_playwright
        except ImportError as exc:
            raise RuntimeError(
                "Playwright is not installed. Install with: pip install playwright && playwright install chromium"
            ) from exc

        timeout_ms = int((timeout_seconds or self.timeout_seconds) * 1000)
        cookie_str = extra_cookie_header or (account.cookie if account else "")
        async with self._semaphore, async_playwright() as pw:
            browser = await pw.chromium.launch(headless=True)
            try:
                context = await browser.new_context(user_agent=self.user_agent)
                parsed_safe = urlparse(safe_url)
                if cookie_str:
                    # If login_url is omitted, bind cookies strictly to the exact initially requested origin.
                    allowed_origin = (
                        url_origin(account.login_url.strip())
                        if (account and account.login_url and account.login_url.strip())
                        else url_origin(safe_url)
                    )
                    if url_origin(safe_url) == allowed_origin and not any(ch in cookie_str for ch in ("\r", "\n", "\x00")):
                        origin_cookie_url = f"{parsed_safe.scheme}://{parsed_safe.netloc}/"
                        cookies = []
                        for part in cookie_str.split(";"):
                            if "=" not in part:
                                continue
                            name, val = part.split("=", 1)
                            clean_name = name.strip()
                            if not clean_name or any(c.isspace() for c in clean_name):
                                continue
                            cookies.append(
                                {
                                    "name": clean_name,
                                    "value": val.strip(),
                                    "url": origin_cookie_url,
                                    "secure": parsed_safe.scheme.lower() == "https",
                                    "sameSite": "Lax",
                                }
                            )
                        if cookies:
                            await context.add_cookies(cookies)

                page = await context.new_page()

                # Enforce SSRF guard on all browser-initiated subresource and navigation requests.
                async def _guard_route(route) -> None:  # type: ignore[no-untyped-def]
                    req_url = route.request.url
                    if req_url.startswith(("data:", "blob:", "about:")):
                        await route.continue_()
                        return
                    try:
                        validate_public_url(
                            req_url,
                            resolve_dns=not self.allow_private,
                            allow_private=self.allow_private,
                        )
                    except Exception:
                        await route.abort("blockedbyclient")
                        return
                    await route.continue_()

                await page.route("**/*", _guard_route)

                response = await page.goto(safe_url, wait_until="networkidle", timeout=timeout_ms)
                final_url = page.url
                validate_public_url(
                    final_url,
                    resolve_dns=not self.allow_private,
                    allow_private=self.allow_private,
                )
                html = await page.content()
                truncated = False
                encoded = html.encode("utf-8", errors="replace")
                if len(encoded) > self.max_html_bytes:
                    html = encoded[: self.max_html_bytes].decode("utf-8", errors="ignore")
                    truncated = True

                status_code = response.status if response else None
                lower = html.lower()
                login_detected = "type=\"password\"" in lower or "type='password'" in lower
                return BrowserRenderResult(
                    url=safe_url,
                    final_url=final_url,
                    html=html,
                    status_code=status_code,
                    login_detected=login_detected,
                    truncated=truncated,
                )
            finally:
                await browser.close()

    async def close(self) -> None:
        return None
