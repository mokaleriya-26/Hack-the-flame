"""HTTP-first webpage and document fetching with SSRF guards, safe login, pagination, and caching."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import Mapping, Protocol
from urllib.parse import urljoin, urlparse

import httpx
from bs4 import BeautifulSoup, Tag

from app.api.schemas import AccountCredentials
from app.core.browser_manager import BrowserManager
from app.services.exceptions import BlockedSourceError, ServiceError
from app.utils.page_cache import SQLitePageCache
from app.utils.safe_http import (
    ResponseTooLargeError,
    SafeHttpClient,
    SafeHttpResponse,
    TooManyRedirectsError,
    UnsafeURLError,
    validate_public_url,
)
from app.utils.url_utils import normalize_url, url_origin

logger = logging.getLogger("flame.fetcher")

_LOGIN_TEXT_RE = re.compile(
    r"\b(sign\s+in\s+to\s+(?:view|continue|read|access|see)|"
    r"log\s+in\s+to\s+(?:view|continue|read|access|see)|"
    r"login\s+required(?:\s+to\s+(?:view|continue|read|see))?|"
    r"please\s+(?:log|sign)\s+in|authentication\s+required|"
    r"members\s+only|you\s+must\s+be\s+logged\s+in|"
    r"your\s+session\s+(?:has\s+)?expired|access\s+denied)\b",
    re.IGNORECASE,
)
_LOGIN_PATH_RE = re.compile(r"/(?:login|log-in|signin|sign-in|auth|sso|session/new)(?:/|$|\?)", re.IGNORECASE)
_JS_SHELL_RE = re.compile(
    r"(enable\s+javascript|javascript\s+is\s+required|you\s+need\s+to\s+enable\s+javascript|"
    r"id=[\"'](?:root|app|__next|__nuxt)[\"']\s*>\s*</div>)",
    re.IGNORECASE,
)
_CHALLENGE_PAGE_RE = re.compile(
    r"(?:<title[^>]*>\s*(?:just\s+a\s+moment\.{0,3}|attention\s+required!?\s*\|\s*cloudflare|"
    r"access\s+(?:denied|temporarily\s+restricted)|403\s*>\s*access\s+temporarily\s+restricted|"
    r"404\s+not\s+found|page\s+not\s+found)\s*</title>|"
    r"_cf_chl_opt|cf-browser-verification|cf-turnstile|checking\s+your\s+browser\s+before\s+accessing|"
    r"enable\s+javascript\s+and\s+cookies\s+to\s+continue|"
    r"detected\s+unusually\s+high\s+request\s+activity|traffic\s+protection)",
    re.IGNORECASE,
)
_NEXT_TEXT_RE = re.compile(r"^\s*(?:next(?:\s+page)?|older|more\s+replies|›|»|→)\s*$", re.IGNORECASE)
_USERNAME_FIELD_RE = re.compile(r"(?:user(?:name)?|email|e-mail|login|account|handle|identifier)", re.IGNORECASE)


def detect_login_wall(
    html: str,
    status_code: int,
    *,
    final_url: str = "",
    requested_url: str = "",
) -> bool:
    """Detect hard (401/403), redirect-based, and soft (200 OK shell) login walls."""
    if status_code in {401, 403}:
        return True
    if final_url and requested_url:
        req_path = urlparse(requested_url).path or ""
        fin_path = urlparse(final_url).path or ""
        if _LOGIN_PATH_RE.search(fin_path) and not _LOGIN_PATH_RE.search(req_path):
            return True
    if not html:
        return False

    soup = BeautifulSoup(html, "html.parser")
    has_password_input = soup.find("input", attrs={"type": re.compile(r"^password$", re.I)}) is not None
    visible_text = soup.get_text(" ", strip=True)
    if has_password_input:
        if len(visible_text) < 1200:
            return True
        if len(visible_text) < 5000 and _LOGIN_TEXT_RE.search(visible_text):
            return True
        pw_input = soup.find("input", attrs={"type": re.compile(r"^password$", re.I)})
        parent_form = pw_input.find_parent("form") if pw_input is not None else None
        if parent_form is not None:
            action = str(parent_form.get("action", ""))
            if _LOGIN_PATH_RE.search(action) and len(visible_text) < 4000:
                return True
    if _LOGIN_TEXT_RE.search(visible_text) and len(visible_text) < 1800:
        return True
    # Strip layout chrome (<nav>, <footer>, <header>, <aside>) so heavy site menus
    # do not mask a short soft login wall inside main/article content.
    if _LOGIN_TEXT_RE.search(visible_text):
        main_soup = BeautifulSoup(html, "html.parser")
        for chrome in main_soup(["nav", "footer", "header", "aside", "script", "style", "noscript"]):
            chrome.decompose()
        primary = main_soup.find("main") or main_soup.find("article") or main_soup
        meaningful_text = primary.get_text(" ", strip=True)
        if meaningful_text and _LOGIN_TEXT_RE.search(meaningful_text) and len(meaningful_text) < 1800:
            return True
    return False


def detect_challenge_or_error_page(html: str, status_code: int = 200) -> str | None:
    """Detect Cloudflare/anti-bot interstitials and soft HTTP 200 error pages."""
    if not html:
        return None
    if _CHALLENGE_PAGE_RE.search(html):
        if "cloudflare" in html.lower() or "_cf_chl_opt" in html.lower() or "just a moment" in html.lower():
            return "cloudflare_challenge"
        soup = BeautifulSoup(html, "html.parser")
        for tag in soup(["script", "style", "noscript"]):
            tag.decompose()
        if len(soup.get_text(" ", strip=True)) < 1500:
            return "soft_error_page"
    if status_code >= 400:
        return f"http_{status_code}"
    return None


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


def _extract_next_page_url(html: str, base_url: str) -> str | None:
    """Find a single unambiguous next-page pagination URL on the current page."""
    soup = BeautifulSoup(html, "html.parser")
    # 1. Explicit <link rel="next">
    link_next = soup.find("link", attrs={"rel": lambda v: v and "next" in ([v] if isinstance(v, str) else v)})
    if link_next and link_next.get("href"):
        return urljoin(base_url, str(link_next["href"]).strip())

    # 2. Explicit <a rel="next">
    a_next = soup.find("a", attrs={"rel": lambda v: v and "next" in ([v] if isinstance(v, str) else v)})
    if a_next and a_next.get("href"):
        return urljoin(base_url, str(a_next["href"]).strip())

    # 3. Anchor inside a pagination container with "next" label/text
    for container in soup.select(".pagination, [aria-label*='pagination' i], [aria-label*='pages' i], nav.pager"):
        for anchor in container.find_all("a", href=True):
            href = str(anchor.get("href", "")).strip()
            if not href or href.startswith(("#", "javascript:", "mailto:")):
                continue
            label = str(anchor.get("aria-label", "")).strip()
            text = anchor.get_text(" ", strip=True)
            if _NEXT_TEXT_RE.match(text) or re.search(r"\bnext(?:\s+page)?\b", label, re.IGNORECASE):
                return urljoin(base_url, href)

    return None


def _build_cookie_header_for_origin(cookies: httpx.Cookies, target_url: str) -> str:
    """Serialize cookies matching `target_url`'s origin into a single Cookie header string."""
    parsed = urlparse(target_url)
    host = (parsed.hostname or "").lower()
    is_https = parsed.scheme.lower() == "https"
    pairs: dict[str, str] = {}
    for cookie in cookies.jar:
        c_domain = (cookie.domain or "").lstrip(".").lower()
        if c_domain and host != c_domain and not host.endswith("." + c_domain):
            continue
        if cookie.secure and not is_https:
            continue
        if cookie.name and cookie.value is not None:
            pairs[cookie.name] = cookie.value
    return "; ".join(f"{k}={v}" for k, v in pairs.items())


def _extract_login_form(html: str, page_url: str) -> tuple[str, dict[str, str], str, str] | None:
    """Return `(action_url, payload_dict, user_field, pass_field)` for the login form, or None."""
    soup = BeautifulSoup(html, "html.parser")
    forms = soup.find_all("form")
    chosen_form: Tag | None = None
    password_input: Tag | None = None

    for form in forms:
        pw = form.find("input", attrs={"type": re.compile(r"^password$", re.I)})
        if pw is not None:
            chosen_form = form
            password_input = pw
            break

    if chosen_form is None or password_input is None:
        return None

    action_raw = str(chosen_form.get("action", "")).strip()
    action_url = urljoin(page_url, action_raw) if action_raw else page_url

    pass_field = str(password_input.get("name", "")).strip()
    if not pass_field:
        return None

    form_data: dict[str, str] = {}
    user_field = ""

    # Preserve all hidden inputs (including CSRF tokens, nonces, state flags).
    for inp in chosen_form.find_all("input"):
        name = str(inp.get("name", "")).strip()
        if not name:
            continue
        inp_type = str(inp.get("type", "text")).strip().lower()
        if inp_type == "hidden":
            form_data[name] = str(inp.get("value", ""))
        elif inp_type == "submit" and name not in form_data:
            form_data[name] = str(inp.get("value", ""))
        elif inp_type == "email" and not user_field:
            user_field = name
        elif inp_type in {"text", "tel", ""} and not user_field:
            if _USERNAME_FIELD_RE.search(name) or _USERNAME_FIELD_RE.search(str(inp.get("id", ""))):
                user_field = name

    # Fallback: pick the first non-hidden text input if username field wasn't matched by name.
    if not user_field:
        for inp in chosen_form.find_all("input"):
            name = str(inp.get("name", "")).strip()
            inp_type = str(inp.get("type", "text")).strip().lower()
            if name and name != pass_field and inp_type in {"text", "email", ""}:
                user_field = name
                break

    if not user_field:
        return None

    return action_url, form_data, user_field, pass_field


def _response_forbids_shared_cache(headers: Mapping[str, str]) -> bool:
    """Return True if response headers indicate private, uncacheable, or cookie-varying content."""
    lowered = {k.lower(): v for k, v in headers.items()}
    cc = lowered.get("cache-control", "").lower()
    if any(tok in cc for tok in ("private", "no-store")):
        return True
    vary = lowered.get("vary", "").lower()
    if vary:
        vary_tokens = {tok.strip() for tok in vary.split(",")}
        if vary_tokens & {"cookie", "authorization", "*"}:
            return True
    if "set-cookie" in lowered:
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
    extra_pages: list[tuple[str, bytes]] = field(default_factory=list)
    pagination_truncated: bool = False
    cacheable: bool = True
    forbids_shared_cache: bool = False
    challenge_kind: str | None = None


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
    """SSRF-safe HTTP-first fetcher with SQLite caching, safe form login, pagination, and optional Playwright."""

    def __init__(
        self,
        http_client: SafeHttpClient,
        *,
        cache: SQLitePageCache | None = None,
        browser_manager: BrowserManager | None = None,
        max_pagination_pages: int = 5,
    ) -> None:
        self.http_client = http_client
        self.cache = cache
        self.browser_manager = browser_manager
        self.max_pagination_pages = max(1, max_pagination_pages)

    async def _perform_form_login(
        self,
        account: AccountCredentials,
        *,
        timeout_seconds: float | None = None,
    ) -> tuple[str | None, str | None]:
        """Attempt a safe, strictly same-origin, CSRF-aware HTML form login.

        Returns `(cookie_header, error_note)`. Never logs credentials, cookies, or tokens.
        """
        login_url = (account.login_url or "").strip()
        username = account.username or ""
        password = account.password or ""
        if not login_url or not username or not password:
            return None, "Login URL or credentials were not provided."

        try:
            safe_login_url = validate_public_url(
                login_url,
                resolve_dns=self.http_client.resolve_dns,
                allow_private=self.http_client.allow_private,
            )
        except UnsafeURLError:
            return None, "Login URL blocked by safety checks."

        allowed_origin = url_origin(safe_login_url)
        timeout = timeout_seconds if timeout_seconds is not None else self.http_client.timeout_seconds
        jar = httpx.Cookies()

        try:
            async with self.http_client._build_client(timeout, cookies=jar) as client:
                # 1. GET login form (manual redirect validation, same origin only).
                cur_url = safe_login_url
                login_html = ""
                for hop in range(self.http_client.max_redirects + 1):
                    resp = await client.get(cur_url, headers={"Accept": "text/html,application/xhtml+xml"})
                    if 300 <= resp.status_code < 400:
                        loc = resp.headers.get("location")
                        if not loc or hop >= self.http_client.max_redirects:
                            return None, "Login page redirect could not be completed safely."
                        nxt = validate_public_url(
                            urljoin(str(resp.url), loc),
                            resolve_dns=self.http_client.resolve_dns,
                            allow_private=self.http_client.allow_private,
                        )
                        if url_origin(nxt) != allowed_origin:
                            return None, "Login page redirected to an untrusted third-party origin."
                        cur_url = nxt
                        continue
                    if resp.status_code >= 400:
                        return None, f"Login page returned HTTP {resp.status_code}."
                    if len(resp.content) > self.http_client.max_bytes:
                        return None, "Login page exceeded size limit."
                    login_html = resp.text
                    cur_url = str(resp.url)
                    break

                parsed_form = _extract_login_form(login_html, cur_url)
                if parsed_form is None:
                    return None, "Could not locate a standard username/password login form."

                action_url, form_data, user_field, pass_field = parsed_form
                safe_action_url = validate_public_url(
                    action_url,
                    resolve_dns=self.http_client.resolve_dns,
                    allow_private=self.http_client.allow_private,
                )
                # NEVER submit credentials to a third-party origin.
                if url_origin(safe_action_url) != allowed_origin:
                    return None, "Refused to send credentials to a third-party form action origin."

                form_data[user_field] = username
                form_data[pass_field] = password

                # 2. POST form credentials (no auto-redirects).
                post_resp = await client.post(
                    safe_action_url,
                    data=form_data,
                    headers={
                        "Accept": "text/html,application/xhtml+xml,*/*;q=0.5",
                        "Referer": cur_url,
                    },
                )

                # Follow safe post-login redirects using GET only (never re-POST credentials).
                after_url = str(post_resp.url)
                after_status = post_resp.status_code
                hop = 0
                while 300 <= after_status < 400 and hop < self.http_client.max_redirects:
                    loc = post_resp.headers.get("location")
                    if not loc:
                        break
                    nxt = validate_public_url(
                        urljoin(after_url, loc),
                        resolve_dns=self.http_client.resolve_dns,
                        allow_private=self.http_client.allow_private,
                    )
                    if url_origin(nxt) != allowed_origin:
                        # Stop following off-origin post-login redirects so cookies don't leak.
                        break
                    post_resp = await client.get(nxt, headers={"Accept": "text/html,application/xhtml+xml"})
                    after_url = str(post_resp.url)
                    after_status = post_resp.status_code
                    hop += 1

                cookie_header = _build_cookie_header_for_origin(client.cookies, safe_login_url)
                if not cookie_header:
                    return None, "Authentication did not establish a session cookie (credentials may be invalid)."
                return cookie_header, None
        except UnsafeURLError:
            return None, "Authentication redirect blocked by safety checks."
        except httpx.TimeoutException:
            return None, "Authentication request timed out."
        except httpx.HTTPError as exc:
            logger.warning("Form login HTTP error: %s", type(exc).__name__)
            return None, f"Authentication request failed ({type(exc).__name__})."

    async def _follow_pagination(
        self,
        initial_url: str,
        initial_html: str,
        *,
        cookie: str | None,
        cookie_origin: str | None,
        timeout_seconds: float | None,
    ) -> tuple[list[tuple[str, bytes]], bool, list[str]]:
        """Safely follow same-origin next-page links up to `max_pagination_pages`."""
        if self.max_pagination_pages <= 1:
            return [], False, []

        base_origin = url_origin(initial_url)
        visited: set[str] = {normalize_url(initial_url)}
        extra_pages: list[tuple[str, bytes]] = []
        notes: list[str] = []
        truncated = False
        current_url = initial_url
        current_html = initial_html

        for _ in range(self.max_pagination_pages - 1):
            next_raw = _extract_next_page_url(current_html, current_url)
            if not next_raw:
                break
            try:
                next_safe = validate_public_url(
                    next_raw,
                    resolve_dns=self.http_client.resolve_dns,
                    allow_private=self.http_client.allow_private,
                )
            except UnsafeURLError:
                notes.append("Skipped unsafe pagination link.")
                break

            if url_origin(next_safe) != base_origin:
                notes.append("Stopped pagination at external origin boundary.")
                break

            norm_next = normalize_url(next_safe)
            if norm_next in visited:
                # Loop guard.
                break
            visited.add(norm_next)

            try:
                next_resp = await self.http_client.get(
                    next_safe,
                    headers={"Accept": "text/html,application/xhtml+xml"},
                    cookie=cookie,
                    cookie_allowed_origin=cookie_origin,
                    timeout_seconds=timeout_seconds,
                )
            except Exception as exc:
                logger.warning("Pagination fetch failed for %s: %s", next_safe, type(exc).__name__)
                notes.append("Stopped pagination due to fetch error.")
                break

            if next_resp.status_code != 200 or "html" not in (next_resp.content_type or ""):
                break
            next_html = next_resp.text()
            if detect_login_wall(next_html, next_resp.status_code, final_url=next_resp.final_url, requested_url=next_safe):
                notes.append("Stopped pagination at authentication wall.")
                break

            extra_pages.append((next_resp.final_url, next_resp.body))
            current_url = next_resp.final_url
            current_html = next_html
        else:
            # Check whether another next page still exists after hitting max_pagination_pages.
            trailing_next = _extract_next_page_url(current_html, current_url)
            if trailing_next:
                try:
                    t_norm = normalize_url(trailing_next)
                    if url_origin(trailing_next) == base_origin and t_norm not in visited:
                        truncated = True
                except Exception:
                    pass

        return extra_pages, truncated, notes

    async def _http_get_safe(
        self,
        url: str,
        *,
        cookie: str | None,
        cookie_origin: str | None,
        timeout_seconds: float | None,
    ) -> SafeHttpResponse:
        try:
            return await self.http_client.get(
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

        cookie = (account.cookie or "").strip() if account else None
        cookie_origin = (account.login_url or "").strip() if account else None
        notes: list[str] = []

        # Step 1: Try existing cookie (if any) or unauthenticated GET first.
        response = await self._http_get_safe(
            url,
            cookie=cookie or None,
            cookie_origin=cookie_origin or None,
            timeout_seconds=timeout_seconds,
        )

        if response.status_code in {404, 410}:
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
        is_html = "html" in content_type or response.body.lstrip()[:64].lower().startswith((b"<!doctype html", b"<html"))
        login_detected = (
            detect_login_wall(response.text(), response.status_code, final_url=response.final_url, requested_url=url)
            if is_html
            else response.status_code in {401, 403}
        )

        # Step 2: If cookie was missing or rejected and form credentials exist, run safe form login.
        session_cookie = cookie or None
        can_form_login = bool(
            account and account.login_url and account.username and account.password
        )
        if can_form_login and (login_detected or (not cookie and response.status_code in {200, 401, 403})):
            # Only perform login when page looks gated OR no cookie was supplied and target shares login origin.
            should_attempt = login_detected or (
                not cookie and url_origin(url) == url_origin(account.login_url)  # type: ignore[union-attr]
            )
            if should_attempt:
                logged_in_cookie, auth_err = await self._perform_form_login(
                    account,  # type: ignore[arg-type]
                    timeout_seconds=timeout_seconds,
                )
                if logged_in_cookie:
                    session_cookie = logged_in_cookie
                    retry_resp = await self._http_get_safe(
                        url,
                        cookie=session_cookie,
                        cookie_origin=cookie_origin or None,
                        timeout_seconds=timeout_seconds,
                    )
                    if retry_resp.status_code < 500:
                        response = retry_resp
                        content_type = response.content_type or "text/html; charset=utf-8"
                        is_html = "html" in content_type or response.body.lstrip()[:64].lower().startswith((b"<!doctype html", b"<html"))
                        login_detected = (
                            detect_login_wall(
                                response.text(),
                                response.status_code,
                                final_url=response.final_url,
                                requested_url=url,
                            )
                            if is_html
                            else response.status_code in {401, 403}
                        )
                        if login_detected:
                            notes.append("Authentication completed but page still appears restricted.")
                elif auth_err:
                    notes.append(auth_err)

        body = response.body
        final_url = response.final_url
        requires_browser = False
        used_browser = False
        extra_pages: list[tuple[str, bytes]] = []
        pagination_truncated = False
        challenge_kind: str | None = None

        if is_html:
            html = response.text()
            challenge_kind = detect_challenge_or_error_page(html, response.status_code)
            if challenge_kind is not None:
                notes.append(f"Blocked or error interstitial detected ({challenge_kind}).")
            requires_browser = False if challenge_kind else detect_js_shell(html)

            parsed_fin = urlparse(final_url)
            skip_browser = (
                challenge_kind is not None
                or bool(parsed_fin.username or parsed_fin.password)
                or "viewcontent.cgi" in (parsed_fin.path or "").lower()
            )
            if (requires_browser or (login_detected and session_cookie)) and self.browser_manager is not None and not skip_browser:
                try:
                    bw_timeout = min(timeout_seconds or 8.0, 8.0)
                    rendered = await self.browser_manager.render(
                        final_url,
                        account=account,
                        timeout_seconds=bw_timeout,
                        extra_cookie_header=session_cookie,
                    )
                    body = rendered.html.encode("utf-8", errors="replace")
                    final_url = rendered.final_url
                    used_browser = True
                    requires_browser = False
                    html = rendered.html
                    login_detected = rendered.login_detected or detect_login_wall(
                        html, rendered.status_code or 200, final_url=final_url, requested_url=url
                    )
                    if rendered.truncated:
                        notes.append("Rendered HTML was truncated to size limit.")
                except Exception as exc:
                    logger.warning("Browser fallback failed for %s: %s", url, type(exc).__name__)
                    notes.append("Dynamic browser rendering unavailable; showing static HTML.")

            # Step 3: Follow safe same-origin pagination links on unlocked HTML pages.
            if not login_detected and not requires_browser and response.status_code == 200:
                pag_timeout = min(timeout_seconds or self.http_client.timeout_seconds, 5.0)
                extra_pages, pagination_truncated, page_notes = await self._follow_pagination(
                    final_url,
                    html,
                    cookie=session_cookie,
                    cookie_origin=cookie_origin or None,
                    timeout_seconds=pag_timeout,
                )
                notes.extend(page_notes)

        forbids_shared = _response_forbids_shared_cache(response.headers) or (challenge_kind is not None) or (response.status_code in {401, 403})
        is_cacheable = (
            account is None
            and not login_detected
            and not extra_pages
            and response.status_code == 200
            and not forbids_shared
        )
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
            extra_pages=extra_pages,
            pagination_truncated=pagination_truncated,
            cacheable=is_cacheable,
            forbids_shared_cache=forbids_shared,
            challenge_kind=challenge_kind,
        )

        # Cache ONLY unauthenticated, non-login-gated, non-paginated, cacheable single-page responses.
        if (
            self.cache is not None
            and self.cache.enabled
            and is_cacheable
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
