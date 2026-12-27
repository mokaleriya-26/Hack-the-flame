"""SSRF-safe, redirect-validating, size-capped async HTTP client."""

from __future__ import annotations

import asyncio
import ipaddress
import random
import socket
import ssl
from dataclasses import dataclass
from typing import Mapping
from urllib.parse import urljoin, urlparse

import certifi
import httpx

from app.utils.url_utils import is_valid_http_url, url_origin

_BLOCKED_HOSTNAMES = frozenset(
    {
        "localhost",
        "localhost.localdomain",
        "metadata.google.internal",
        "metadata.goog",
        "ip6-localhost",
        "ip6-loopback",
    }
)
_CLOUD_METADATA_IPS = frozenset(
    {
        ipaddress.ip_address("169.254.169.254"),
        ipaddress.ip_address("169.254.170.2"),
        ipaddress.ip_address("100.100.100.200"),
    }
)


class UnsafeURLError(ValueError):
    """Raised when a URL fails scheme, hostname, or IP safety checks."""


class ResponseTooLargeError(RuntimeError):
    """Raised when an HTTP response body exceeds `max_bytes`."""


class TooManyRedirectsError(RuntimeError):
    """Raised when a server exceeds `max_redirects`."""


@dataclass(slots=True)
class SafeHttpResponse:
    """Bounded, UTF-8-ready HTTP response returned by `SafeHttpClient`."""

    url: str
    final_url: str
    status_code: int
    headers: dict[str, str]
    body: bytes

    @property
    def content_type(self) -> str:
        return self.headers.get("content-type", "").lower()

    @property
    def last_modified(self) -> str | None:
        return self.headers.get("last-modified")

    def text(self) -> str:
        charset = "utf-8"
        ct = self.content_type
        if "charset=" in ct:
            charset = ct.split("charset=", 1)[1].split(";", 1)[0].strip().strip('"') or "utf-8"
        try:
            return self.body.decode(charset, errors="replace")
        except LookupError:
            return self.body.decode("utf-8", errors="replace")


def _is_disallowed_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return (
        ip in _CLOUD_METADATA_IPS
        or ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    )


def _parse_ipv4_part(part: str) -> int | None:
    """Parse a single decimal, octal, or hexadecimal IPv4 component."""
    if not part:
        return None
    low = part.lower()
    if low.startswith("0x"):
        if len(low) == 2 or not all(ch in "0123456789abcdef" for ch in low[2:]):
            return None
        return int(low, 16)
    if len(low) > 1 and low.startswith("0"):
        if not all(ch in "01234567" for ch in low[1:]):
            return None
        return int(low, 8)
    if not low.isdigit():
        return None
    return int(low, 10)


def _parse_non_canonical_ipv4(hostname: str) -> ipaddress.IPv4Address | None:
    """Parse decimal/hex/octal/shorthand IPv4 literals (e.g. 2130706433, 0x7f000001, 0177.0.0.1, 127.1)."""
    parts = hostname.split(".")
    if not (1 <= len(parts) <= 4):
        return None
    nums: list[int] = []
    for p in parts:
        val = _parse_ipv4_part(p)
        if val is None or val < 0:
            return None
        nums.append(val)
    if len(nums) == 1:
        ip_int = nums[0]
        if ip_int > 0xFFFFFFFF:
            return None
        return ipaddress.IPv4Address(ip_int)
    if any(n > 0xFF for n in nums[:-1]):
        return None
    remaining_bits = 8 * (5 - len(nums))
    if nums[-1] >= (1 << remaining_bits):
        return None
    ip_int = nums[-1]
    for i, n in enumerate(nums[:-1]):
        ip_int |= n << (8 * (3 - i))
    return ipaddress.IPv4Address(ip_int)


def validate_public_url(
    url: str,
    *,
    resolve_dns: bool = True,
    allow_private: bool = False,
) -> str:
    """Validate that `url` is safe to fetch (HTTP/HTTPS, non-local, non-private).

    Blocks localhost, private RFC1918/ULA ranges, link-local / cloud metadata
    endpoints, and unsupported schemes. DNS resolution checks resolved IPs when
    `resolve_dns=True` to defend against hostnames pointing at internal IPs.
    """
    cleaned = url.strip()
    if not is_valid_http_url(cleaned):
        raise UnsafeURLError("Only absolute HTTP and HTTPS URLs are permitted.")

    parsed = urlparse(cleaned)
    hostname = (parsed.hostname or "").lower().rstrip(".")
    if not hostname:
        raise UnsafeURLError("URL is missing a hostname.")

    if allow_private:
        return cleaned

    if hostname in _BLOCKED_HOSTNAMES or hostname.endswith(".localhost"):
        raise UnsafeURLError(f"Blocked internal hostname: {hostname}")

    # Direct IP literal check (canonical IPv4/IPv6 plus non-canonical IPv4 encodings).
    try:
        ip_literal: ipaddress.IPv4Address | ipaddress.IPv6Address | None = ipaddress.ip_address(hostname)
    except ValueError:
        ip_literal = _parse_non_canonical_ipv4(hostname)

    if ip_literal is not None:
        if _is_disallowed_ip(ip_literal):
            raise UnsafeURLError(f"Blocked non-public IP address: {hostname}")
        return cleaned

    if resolve_dns:
        port = parsed.port if parsed.port is not None else (443 if parsed.scheme == "https" else 80)
        try:
            infos = socket.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)
        except socket.gaierror as exc:
            raise UnsafeURLError(f"Could not resolve hostname: {hostname}") from exc
        if not infos:
            raise UnsafeURLError(f"No DNS records for hostname: {hostname}")
        for info in infos:
            sockaddr = info[4]
            if not sockaddr:
                continue
            addr_str = str(sockaddr[0]).split("%", 1)[0]
            try:
                resolved_ip = ipaddress.ip_address(addr_str)
            except ValueError:
                continue
            if _is_disallowed_ip(resolved_ip):
                raise UnsafeURLError(f"Hostname {hostname} resolved to blocked IP: {addr_str}")

    return cleaned


def _sanitize_cookie_header(cookie: str | None) -> str | None:
    """Validate a Cookie header string and reject malformed/control-character payloads."""
    if not cookie or not cookie.strip():
        return None
    raw = cookie.strip()
    if any(ch in raw for ch in ("\r", "\n", "\x00")):
        raise UnsafeURLError("Malformed cookie header rejected.")
    valid_pairs: list[str] = []
    for part in raw.split(";"):
        piece = part.strip()
        if not piece:
            continue
        if "=" not in piece:
            continue
        name, val = piece.split("=", 1)
        name = name.strip()
        if not name or any(c.isspace() for c in name):
            continue
        valid_pairs.append(f"{name}={val.strip()}")
    return "; ".join(valid_pairs) if valid_pairs else None


def build_domain_user_agent(default_ua: str, url: str, sec_contact: str | None = None) -> str:
    """Return a compliant User-Agent (includes operator contact for `sec.gov` when configured)."""
    host = (urlparse(url).hostname or "").lower().rstrip(".")
    if (host == "sec.gov" or host.endswith(".sec.gov")) and sec_contact and sec_contact.strip():
        contact = sec_contact.strip().replace("\r", "").replace("\n", "")
        return f"FlameAgentSearch/0.1 ({contact})"
    return default_ua


class SafeHttpClient:
    """Async HTTP client with SSRF guards, manual redirect validation, and byte caps."""

    def __init__(
        self,
        *,
        timeout_seconds: float = 10.0,
        max_bytes: int = 16_777_216,
        max_redirects: int = 5,
        user_agent: str = "FlameAgentSearch/0.1",
        sec_user_agent_contact: str | None = None,
        allow_private: bool = False,
        resolve_dns: bool = True,
        transport: httpx.AsyncBaseTransport | None = None,
        max_transient_retries: int = 1,
    ) -> None:
        self.timeout_seconds = timeout_seconds
        self.max_bytes = max_bytes
        self.max_redirects = max_redirects
        self.user_agent = user_agent
        self.sec_user_agent_contact = sec_user_agent_contact
        self.allow_private = allow_private
        self.resolve_dns = resolve_dns
        self._transport = transport
        self.max_transient_retries = max(0, max_transient_retries)

    def _build_client(self, timeout: float, *, cookies: httpx.Cookies | None = None) -> httpx.AsyncClient:
        # Explicitly use certifi's CA bundle so TLS works reliably on macOS & Windows.
        ssl_context = ssl.create_default_context(cafile=certifi.where())
        return httpx.AsyncClient(
            timeout=httpx.Timeout(timeout),
            follow_redirects=False,
            verify=ssl_context,
            transport=self._transport,
            cookies=cookies,
            headers={"User-Agent": self.user_agent},
        )

    async def request(
        self,
        method: str,
        url: str,
        *,
        params: Mapping[str, str | int] | None = None,
        headers: Mapping[str, str] | None = None,
        json_body: dict[str, object] | None = None,
        form_data: Mapping[str, str] | None = None,
        cookie: str | None = None,
        cookie_allowed_origin: str | None = None,
        timeout_seconds: float | None = None,
    ) -> SafeHttpResponse:
        """Perform a guarded HTTP request, revalidating every redirect target."""
        current_url = validate_public_url(
            url,
            resolve_dns=self.resolve_dns,
            allow_private=self.allow_private,
        )
        timeout = timeout_seconds if timeout_seconds is not None else self.timeout_seconds
        req_headers = dict(headers or {})
        clean_cookie = _sanitize_cookie_header(cookie)
        # If login_url is omitted, bind cookie strictly to the exact initially requested origin.
        if cookie_allowed_origin and cookie_allowed_origin.strip():
            allowed_origin = url_origin(cookie_allowed_origin.strip())
        elif clean_cookie:
            allowed_origin = url_origin(current_url)
        else:
            allowed_origin = None

        initial_origin = url_origin(current_url)
        async with self._build_client(timeout) as client:
            for redirect_count in range(self.max_redirects + 1):
                if redirect_count > 0:
                    # Never let response Set-Cookie headers leak across redirect hops.
                    client.cookies.clear()
                hop_headers = dict(req_headers)
                hop_headers.setdefault(
                    "User-Agent",
                    build_domain_user_agent(self.user_agent, current_url, self.sec_user_agent_contact),
                )
                same_initial_origin = url_origin(current_url) == initial_origin
                if not same_initial_origin:
                    # Strip any caller-supplied Cookie / Authorization headers on cross-origin redirects.
                    for hk in list(hop_headers.keys()):
                        if hk.lower() in {"cookie", "authorization"}:
                            hop_headers.pop(hk, None)
                if clean_cookie and allowed_origin and url_origin(current_url) == allowed_origin:
                    hop_headers["Cookie"] = clean_cookie

                req_method = method if redirect_count == 0 else "GET"
                req_params = params if redirect_count == 0 else None
                req_json = json_body if redirect_count == 0 else None
                req_data = form_data if redirect_count == 0 else None

                async with client.stream(
                    req_method,
                    current_url,
                    params=req_params,
                    headers=hop_headers,
                    json=req_json,
                    data=req_data,
                ) as response:
                    if 300 <= response.status_code < 400:
                        location = response.headers.get("location")
                        if not location:
                            return SafeHttpResponse(
                                url=url,
                                final_url=str(response.url),
                                status_code=response.status_code,
                                headers={k.lower(): v for k, v in response.headers.items()},
                                body=b"",
                            )
                        if redirect_count >= self.max_redirects:
                            raise TooManyRedirectsError(
                                f"Exceeded max redirects ({self.max_redirects})."
                            )
                        next_url = urljoin(str(response.url), location)
                        current_url = validate_public_url(
                            next_url,
                            resolve_dns=self.resolve_dns,
                            allow_private=self.allow_private,
                        )
                        continue

                    chunks: list[bytes] = []
                    total = 0
                    async for chunk in response.aiter_bytes():
                        total += len(chunk)
                        if total > self.max_bytes:
                            raise ResponseTooLargeError(
                                f"Response exceeded {self.max_bytes} bytes limit."
                            )
                        chunks.append(chunk)

                    return SafeHttpResponse(
                        url=url,
                        final_url=str(response.url),
                        status_code=response.status_code,
                        headers={k.lower(): v for k, v in response.headers.items()},
                        body=b"".join(chunks),
                    )

        raise TooManyRedirectsError(f"Exceeded max redirects ({self.max_redirects}).")

    async def get(
        self,
        url: str,
        *,
        params: Mapping[str, str | int] | None = None,
        headers: Mapping[str, str] | None = None,
        cookie: str | None = None,
        cookie_allowed_origin: str | None = None,
        timeout_seconds: float | None = None,
        max_retries: int | None = None,
    ) -> SafeHttpResponse:
        retries = self.max_transient_retries if max_retries is None else max(0, max_retries)
        attempt = 0
        while True:
            try:
                resp = await self.request(
                    "GET",
                    url,
                    params=params,
                    headers=headers,
                    cookie=cookie,
                    cookie_allowed_origin=cookie_allowed_origin,
                    timeout_seconds=timeout_seconds,
                )
            except (httpx.ConnectTimeout, httpx.ConnectError, httpx.RemoteProtocolError):
                if attempt >= retries:
                    raise
                delay = min(1.0, 0.2 * (2**attempt)) + random.uniform(0.02, 0.12)
                attempt += 1
                await asyncio.sleep(delay)
                continue

            if resp.status_code in {502, 503, 504} and attempt < retries:
                delay = min(1.0, 0.2 * (2**attempt)) + random.uniform(0.02, 0.12)
                attempt += 1
                await asyncio.sleep(delay)
                continue
            return resp

    async def post_json(
        self,
        url: str,
        *,
        json_body: dict[str, object],
        headers: Mapping[str, str] | None = None,
        timeout_seconds: float | None = None,
    ) -> SafeHttpResponse:
        return await self.request(
            "POST",
            url,
            headers=headers,
            json_body=json_body,
            timeout_seconds=timeout_seconds,
        )
