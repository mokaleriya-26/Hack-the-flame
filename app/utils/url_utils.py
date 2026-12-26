"""URL validation, normalization, tracking-parameter removal, and fingerprinting."""

from __future__ import annotations

import hashlib
import re
from urllib.parse import parse_qsl, urlencode, urljoin, urlparse, urlunparse

_TRACKING_PARAM_PREFIXES = ("utm_", "mtm_", "pk_", "ga_", "hsa_")
_TRACKING_PARAM_NAMES = frozenset(
    {
        "fbclid",
        "gclid",
        "dclid",
        "gbraid",
        "wbraid",
        "msclkid",
        "yclid",
        "mc_cid",
        "mc_eid",
        "igshid",
        "mkt_tok",
        "ref_src",
        "ref_url",
        "spm",
        "si",
        "ved",
        "usg",
        "sca_esv",
        "sxsrf",
        "_ga",
        "_gl",
        "oly_anon_id",
        "oly_enc_id",
    }
)
_WS_RE = re.compile(r"\s+")
_PUNCT_RE = re.compile(r"[^\w\s]+")


def is_valid_http_url(url: str) -> bool:
    """Return True if `url` is an absolute HTTP or HTTPS URL with a valid host."""
    try:
        parsed = urlparse(url.strip())
    except Exception:
        return False
    return parsed.scheme in {"http", "https"} and bool(parsed.hostname)


def resolve_candidate_url(raw_url: str, base_url: str | None = None) -> str | None:
    """Resolve a possibly relative URL against `base_url` and validate HTTP(S)."""
    candidate = raw_url.strip()
    if not candidate:
        return None
    if base_url:
        candidate = urljoin(base_url, candidate)
    if not is_valid_http_url(candidate):
        return None
    return candidate


def strip_fragment(url: str) -> str:
    """Remove only the `#fragment` component while preserving scheme, host, path, and query."""
    cleaned = url.strip()
    if "#" not in cleaned:
        return cleaned
    parsed = urlparse(cleaned)
    return urlunparse(parsed._replace(fragment=""))


def extract_domain(url: str) -> str:
    """Return the normalized lowercase hostname without a leading `www.`."""
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower().rstrip(".")
    return host[4:] if host.startswith("www.") else host


def url_origin(url: str) -> tuple[str, str, int]:
    """Return `(scheme, hostname, effective_port)` for origin-scoping cookies."""
    parsed = urlparse(url)
    scheme = parsed.scheme.lower()
    host = (parsed.hostname or "").lower()
    port = parsed.port if parsed.port is not None else (443 if scheme == "https" else 80)
    return (scheme, host, port)


def normalize_url(url: str) -> str:
    """Canonicalize an HTTP(S) URL for deduplication while preserving meaningful query params."""
    parsed = urlparse(url.strip())
    scheme = parsed.scheme.lower()
    hostname = (parsed.hostname or "").lower().rstrip(".")
    if hostname.startswith("www."):
        hostname = hostname[4:]

    port = parsed.port
    default_port = 443 if scheme == "https" else 80
    netloc = f"{hostname}:{port}" if port and port != default_port else hostname

    path = re.sub(r"/{2,}", "/", parsed.path or "/")
    if len(path) > 1 and path.endswith("/"):
        path = path.rstrip("/")

    filtered_params = [
        (key, value)
        for key, value in parse_qsl(parsed.query, keep_blank_values=False)
        if not key.lower().startswith(_TRACKING_PARAM_PREFIXES)
        and key.lower() not in _TRACKING_PARAM_NAMES
    ]
    filtered_params.sort()
    query = urlencode(filtered_params, doseq=True)

    return urlunparse((scheme, netloc, path, "", query, ""))


def content_fingerprint(title: str, snippet: str) -> str:
    """Compute a normalized SHA-256 fingerprint for exact/near-duplicate content detection."""
    text = f"{title} {snippet}".lower()
    text = _PUNCT_RE.sub(" ", text)
    text = _WS_RE.sub(" ", text).strip()
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:24]
