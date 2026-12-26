"""HTTP-first webpage and document fetching with SSRF guards, caching, and wall detection."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import Protocol

import httpx
from bs4 import BeautifulSoup

from app.api.schemas import AccountCredentials
from app.core.browser_manager import BrowserManager
from app.services.exceptions import BlockedSourceError, ServiceError
from app.utils.page_cache import SQLitePageCache
from app.utils.safe_http import (
    ResponseTooLargeError,
    SafeHttpClient,
    TooManyRedirectsError,
    UnsafeURLError,
)

logger = logging.getLogger("flame.fetcher")

_LOGIN_TEXT_RE = re.compile(
    r"\b(sign\s+in\s+to\s+(?:view|continue|read|access)|"
    r"log\s+in\s+to\s+(?:view|continue|read|access)|"
    r"please\s+log\s+in|authentication\s+required|"
    r"members\s+only|you\s+must\s+be\s+logged\s+in)\b",
    re.IGNORECASE,
)
_JS_SHELL_RE = re.compile(
    r"(enable\s+javascript|javascript\s+is\s+required|you\s+need\s+to\s+enable\s+javascript|"
    r"id=[\"'](?:root|app|__next|__nuxt)[\"']\s*>\s*</div>)",
    re.IGNORECASE,
)


def detect_login_wall(html: str, status_code: int) -> bool:
    """Detect both hard (401/403) and soft (200 OK shell) login walls."""
    if status_code in {401, 403}:
        return True
    if not html:
        return False
    soup = BeautifulSoup(html, "html.parser")
    has_password_input = soup.find("input", attrs={"type": re.compile(r"^password$", re.I)}) is not None
    visible_text = soup.get_text(" ", strip=True)
    if has_password_input and len(visible_text) < 1200:
        return True
    if _LOGIN_TEXT_RE.search(visible_text) and len(visible_text) < 1500:
        return True
    return False


def detect_js_shell(html: str) -> bool:
    """Return True when HTML looks like an unrendered client-side SPA shell."""
    if not html:
        return False
    soup = BeautifulSoup(html, "html.parser")
    script_count = len(soup.find_all("script"))
    for tag in soup(["script", "style", "noscript", "svg"]):
        tag.decompose()
    visible_text = soup.get_text(" ", strip=True)
    if len(visible_text) < 180 and (script_count >= 1 and _JS_SHELL_RE.search(html)):
        return True
    if len(visible_text) < 60 and script_count >= 2:
        return True
    return False


@dataclass(slots=True)
class FetchedPage:
    """Raw fetched response payload and metadata (never logged in full)."""

    url: str
    final_url: str
    status_code: int
    content_type: str
    body: bytes
    encoding: str = "utf-8"
    last_modified: str | None = None
    from_cache: bool = False
    requires_browser: bool = False
    login_detected: bool = False
    used_browser: bool = False
    notes: list[str] = field(default_factory=list)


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


class SafeWebpageFetcher:
    """SSRF-safe HTTP-first fetcher with SQLite caching, wall detection, and optional Playwright."""

    def __init__(
        self,
        http_client: SafeHttpClient,
        *,
        cache: SQLitePageCache | None = None,
        browser_manager: BrowserManager | None = None,
    ) -> None:
        self.http_client = http_client
        self.cache = cache
        self.browser_manager = browser_manager

    async def fetch(
        self,
        url: str,
        account: AccountCredentials | None = None,
        timeout_seconds: float | None = None,
    ) -> FetchedPage:
        # Check cache only for unauthenticated requests.
        if self.cache is not None and self.cache.enabled and account is None:
            cached = self.cache.get_page(url)
            if cached is not None:
                logger.info("Page cache hit | url=%s", url)
                return FetchedPage(
                    url=cached["url"],
                    final_url=cached["final_url"],
                    status_code=int(cached["status_code"]),
                    content_type=str(cached["content_type"]),
                    body=cached["body"],
                    encoding=str(cached.get("encoding", "utf-8")),
                    last_modified=cached.get("last_modified"),
                    from_cache=True,
                    requires_browser=bool(cached.get("requires_browser", False)),
                    login_detected=bool(cached.get("login_detected", False)),
                    used_browser=bool(cached.get("used_browser", False)),
                    notes=list(cached.get("notes", [])),
                )

        cookie = account.cookie if account else None
        cookie_origin = account.login_url if account else None

        try:
            response = await self.http_client.get(
                url,
                headers={"Accept": "text/html,application/xhtml+xml,application/pdf,text/plain;q=0.9,*/*;q=0.5"},
                cookie=cookie,
                cookie_allowed_origin=cookie_origin,
                timeout_seconds=timeout_seconds,
            )
        except UnsafeURLError as exc:
            raise BlockedSourceError(str(exc)) from exc
        except (TooManyRedirectsError, ResponseTooLargeError) as exc:
            raise ServiceError(code="blocked", message=str(exc), status_code=502) from exc
        except httpx.TimeoutException as exc:
            raise ServiceError(code="internal", message="Target URL request timed out.", status_code=504) from exc
        except httpx.HTTPError as exc:
            raise ServiceError(
                code="internal",
                message=f"Failed to fetch target URL: {type(exc).__name__}",
                status_code=502,
            ) from exc

        if response.status_code == 404 or response.status_code == 410:
            raise ServiceError(
                code="not_found",
                message=f"Target URL returned HTTP {response.status_code}.",
                status_code=404,
            )
        if response.status_code >= 500:
            raise ServiceError(
                code="internal",
                message=f"Target URL returned HTTP {response.status_code}.",
                status_code=502,
            )

        content_type = response.content_type or "text/html; charset=utf-8"
        body = response.body
        final_url = response.final_url
        login_detected = False
        requires_browser = False
        used_browser = False
        notes: list[str] = []

        is_html = "html" in content_type or body.lstrip()[:64].lower().startswith((b"<!doctype html", b"<html"))
        if is_html:
            html = response.text()
            login_detected = detect_login_wall(html, response.status_code)
            requires_browser = detect_js_shell(html)

            if (requires_browser or (login_detected and account and account.cookie)) and self.browser_manager is not None:
                try:
                    rendered = await self.browser_manager.render(
                        final_url,
                        account=account,
                        timeout_seconds=timeout_seconds,
                    )
                    body = rendered.html.encode("utf-8", errors="replace")
                    final_url = rendered.final_url
                    used_browser = True
                    requires_browser = False
                    login_detected = rendered.login_detected or detect_login_wall(rendered.html, rendered.status_code or 200)
                    if rendered.truncated:
                        notes.append("Rendered HTML was truncated to size limit.")
                except Exception as exc:
                    logger.warning("Browser fallback failed for %s: %s", url, type(exc).__name__)
                    notes.append("Dynamic browser rendering unavailable; showing static HTML.")
        elif response.status_code in {401, 403}:
            login_detected = True

        page = FetchedPage(
            url=url,
            final_url=final_url,
            status_code=response.status_code,
            content_type=content_type,
            body=body,
            encoding="utf-8",
            last_modified=response.last_modified,
            from_cache=False,
            requires_browser=requires_browser,
            login_detected=login_detected,
            used_browser=used_browser,
            notes=notes,
        )

        # Cache only unauthenticated, non-login-gated responses.
        if (
            self.cache is not None
            and self.cache.enabled
            and account is None
            and not login_detected
            and response.status_code == 200
        ):
            self.cache.set_page(
                url,
                {
                    "url": page.url,
                    "final_url": page.final_url,
                    "status_code": page.status_code,
                    "content_type": page.content_type,
                    "body": page.body,
                    "encoding": page.encoding,
                    "last_modified": page.last_modified,
                    "requires_browser": page.requires_browser,
                    "login_detected": page.login_detected,
                    "used_browser": page.used_browser,
                    "notes": page.notes,
                },
            )

        return page
