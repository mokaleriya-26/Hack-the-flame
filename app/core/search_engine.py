"""Source discovery adapters, URL normalization, and candidate deduplication."""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Protocol
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

import httpx
from bs4 import BeautifulSoup

from app.api.schemas import AccountCredentials, SourceHint
from app.core.freshness_checker import extract_iso_date
from app.core.query_processor import ProcessedQuery
from app.services.exceptions import ServiceError
from app.utils.safe_http import (
    ResponseTooLargeError,
    SafeHttpClient,
    TooManyRedirectsError,
    UnsafeURLError,
)
from app.utils.url_utils import (
    content_fingerprint,
    extract_domain,
    normalize_url,
    resolve_candidate_url,
    strip_fragment,
)

logger = logging.getLogger("flame.search")


@dataclass(slots=True)
class CandidateDocument:
    """Normalized unranked source candidate returned by a discovery provider."""

    url: str
    title: str
    snippet: str = ""
    published_date: str | None = None
    last_modified: str | None = None
    origin: str = "unknown"
    canonical_url: str = ""
    domain: str = ""
    retrieved_at: str = field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )
    body_text: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.canonical_url and self.url:
            self.canonical_url = normalize_url(self.url)
        if not self.domain and self.url:
            self.domain = extract_domain(self.url)


class SearchEngine(Protocol):
    """Contract for discovering candidate URLs for a processed query."""

    async def search(
        self,
        processed_query: ProcessedQuery,
        source: SourceHint | None = None,
        account: AccountCredentials | None = None,
        limit: int = 20,
    ) -> list[CandidateDocument]:
        """Discover candidate web sources without logging `account`."""
        ...


class SearchProvider(Protocol):
    """Adapter contract for an individual search provider."""

    name: str

    async def search(
        self,
        query: str,
        *,
        limit: int,
        account: AccountCredentials | None = None,
    ) -> list[CandidateDocument]:
        """Return unranked candidate documents for `query`."""
        ...


def _append_query_param(base_url: str, param_name: str, query_value: str) -> str:
    parsed = urlparse(base_url)
    params = [(k, v) for k, v in parse_qsl(parsed.query, keep_blank_values=True) if k != param_name]
    params.append((param_name, query_value))
    return urlunparse(parsed._replace(query=urlencode(params, doseq=True)))


def _first_str(mapping: dict[str, Any], keys: tuple[str, ...]) -> str:
    for key in keys:
        value = mapping.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def _parse_json_candidates(
    data: Any,
    *,
    base_url: str,
    origin: str,
    limit: int,
    last_modified_header: str | None = None,
) -> list[CandidateDocument]:
    """Parse common JSON search response shapes into `CandidateDocument` items."""
    raw_items: list[Any] = []
    if isinstance(data, list):
        raw_items = data
    elif isinstance(data, dict):
        for container_key in ("results", "items", "data", "hits", "pages", "documents"):
            value = data.get(container_key)
            if isinstance(value, list):
                raw_items = value
                break
        # Brave Search nested shape: {"web": {"results": [...]}}
        if not raw_items and isinstance(data.get("web"), dict):
            web_results = data["web"].get("results")
            if isinstance(web_results, list):
                raw_items = web_results

    candidates: list[CandidateDocument] = []
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        raw_url = _first_str(item, ("url", "link", "href", "uri"))
        resolved = resolve_candidate_url(raw_url, base_url=base_url)
        if not resolved:
            continue
        title = _first_str(item, ("title", "name", "heading")) or extract_domain(resolved)
        snippet = _first_str(item, ("snippet", "description", "summary", "excerpt", "content", "abstract"))
        raw_date = _first_str(item, ("date", "published_date", "published", "pub_date", "age", "updated_at", "updated"))
        published_date = extract_iso_date(raw_date) if raw_date else None
        raw_modified = _first_str(item, ("last_modified", "modified", "updated_at", "updated"))
        last_modified = extract_iso_date(raw_modified) if raw_modified else extract_iso_date(last_modified_header)

        candidates.append(
            CandidateDocument(
                url=resolved,
                title=title,
                snippet=snippet[:1200],
                published_date=published_date,
                last_modified=last_modified,
                origin=origin,
                metadata={"provider_raw_date": raw_date} if raw_date and not published_date else {},
            )
        )
        if len(candidates) >= limit:
            break
    return candidates


def _parse_html_candidates(
    html: str,
    *,
    base_url: str,
    origin: str,
    limit: int,
    last_modified_header: str | None = None,
) -> list[CandidateDocument]:
    """Parse HTML search result pages cleanly using BeautifulSoup (`html.parser`)."""
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style", "noscript", "svg", "nav", "footer"]):
        tag.decompose()

    header_date = extract_iso_date(last_modified_header)
    candidates: list[CandidateDocument] = []

    # First prefer semantic result blocks (article, .result, li, section with link).
    blocks = soup.select("article, .result, .search-result, .results li, main li, ol li")
    if not blocks:
        blocks = soup.select("main, body")

    seen_urls: set[str] = set()
    for block in blocks:
        anchors = block.find_all("a", href=True)
        if not anchors:
            continue

        # If we fell back to <main>/<body>, iterate each anchor individually.
        if block.name in {"main", "body"}:
            for anchor in anchors:
                href = str(anchor.get("href", "")).strip()
                if href.startswith(("#", "mailto:", "javascript:")):
                    continue
                resolved = resolve_candidate_url(href, base_url=base_url)
                if not resolved:
                    continue
                canonical = normalize_url(resolved)
                if canonical in seen_urls:
                    continue
                title = anchor.get_text(" ", strip=True)
                if not title:
                    continue
                parent = anchor.parent
                snippet = parent.get_text(" ", strip=True) if parent else ""
                if snippet == title:
                    snippet = ""
                seen_urls.add(canonical)
                candidates.append(
                    CandidateDocument(
                        url=resolved,
                        title=title[:300],
                        snippet=snippet[:1200],
                        published_date=extract_iso_date(snippet),
                        last_modified=header_date,
                        origin=origin,
                    )
                )
                if len(candidates) >= limit:
                    return candidates
            continue

        anchor = block.select_one("h1 a[href], h2 a[href], h3 a[href], h4 a[href], a[href]")
        if anchor is None:
            continue
        href = str(anchor.get("href", "")).strip()
        if href.startswith(("#", "mailto:", "javascript:")):
            continue
        resolved = resolve_candidate_url(href, base_url=base_url)
        if not resolved:
            continue
        canonical = normalize_url(resolved)
        if canonical in seen_urls:
            continue

        title = anchor.get_text(" ", strip=True) or extract_domain(resolved)
        time_el = block.find("time")
        time_raw = str(time_el.get("datetime", "")).strip() if time_el else ""
        if not time_raw and time_el:
            time_raw = time_el.get_text(" ", strip=True)

        block_text = block.get_text(" ", strip=True)
        snippet = block_text.replace(title, "", 1).strip(" -|:\t\n")
        pub_date = extract_iso_date(time_raw) or extract_iso_date(block_text)

        seen_urls.add(canonical)
        candidates.append(
            CandidateDocument(
                url=resolved,
                title=title[:300],
                snippet=snippet[:1200],
                published_date=pub_date,
                last_modified=header_date,
                origin=origin,
            )
        )
        if len(candidates) >= limit:
            break

    return candidates


class DirectSearchUrlProvider:
    """Adapter for benchmark-supplied `source.search_url` endpoints (JSON or HTML)."""

    name = "direct_search_url"

    def __init__(
        self,
        search_url: str,
        http_client: SafeHttpClient,
        *,
        query_param: str = "q",
    ) -> None:
        self.search_url = search_url
        self.http_client = http_client
        self.query_param = query_param

    async def search(
        self,
        query: str,
        *,
        limit: int,
        account: AccountCredentials | None = None,
    ) -> list[CandidateDocument]:
        target_url = _append_query_param(self.search_url, self.query_param, query)
        cookie = account.cookie if account else None
        cookie_origin = account.login_url if account else None

        response = await self.http_client.get(
            target_url,
            headers={"Accept": "application/json, text/html;q=0.9"},
            cookie=cookie,
            cookie_allowed_origin=cookie_origin,
        )
        if response.status_code >= 400:
            raise RuntimeError(f"Direct search URL returned HTTP {response.status_code}")

        body_text = response.text()
        content_type = response.content_type

        if "json" in content_type or body_text.lstrip().startswith(("{", "[")):
            try:
                parsed = json.loads(body_text)
            except json.JSONDecodeError as exc:
                raise RuntimeError("Direct search URL returned invalid JSON.") from exc
            return _parse_json_candidates(
                parsed,
                base_url=response.final_url,
                origin=self.name,
                limit=limit,
                last_modified_header=response.last_modified,
            )

        return _parse_html_candidates(
            body_text,
            base_url=response.final_url,
            origin=self.name,
            limit=limit,
            last_modified_header=response.last_modified,
        )


class ConfigurableJsonSearchProvider:
    """Adapter for self-hosted/generic JSON search endpoints (e.g., SearXNG `?format=json`)."""

    name = "generic_json"

    def __init__(
        self,
        endpoint_url: str,
        http_client: SafeHttpClient,
        *,
        query_param: str = "q",
    ) -> None:
        self.endpoint_url = endpoint_url
        self.http_client = http_client
        self.query_param = query_param

    async def search(
        self,
        query: str,
        *,
        limit: int,
        account: AccountCredentials | None = None,
    ) -> list[CandidateDocument]:
        # Never forward benchmark site cookies to third-party/fallback providers.
        response = await self.http_client.get(
            self.endpoint_url,
            params={self.query_param: query},
            headers={"Accept": "application/json"},
        )
        if response.status_code >= 400:
            raise RuntimeError(f"JSON search provider returned HTTP {response.status_code}")
        data = json.loads(response.text())
        return _parse_json_candidates(
            data,
            base_url=self.endpoint_url,
            origin=self.name,
            limit=limit,
            last_modified_header=response.last_modified,
        )


class BraveSearchProvider:
    """Optional fallback provider using the Brave Search API (`BRAVE_SEARCH_API_KEY`)."""

    name = "brave"
    ENDPOINT = "https://api.search.brave.com/res/v1/web/search"

    def __init__(self, api_key: str, http_client: SafeHttpClient) -> None:
        self._api_key = api_key
        self.http_client = http_client

    async def search(
        self,
        query: str,
        *,
        limit: int,
        account: AccountCredentials | None = None,
    ) -> list[CandidateDocument]:
        response = await self.http_client.get(
            self.ENDPOINT,
            params={"q": query, "count": min(max(limit, 1), 20)},
            headers={
                "Accept": "application/json",
                "X-Subscription-Token": self._api_key,
            },
        )
        if response.status_code >= 400:
            raise RuntimeError(f"Brave Search returned HTTP {response.status_code}")
        data = json.loads(response.text())
        return _parse_json_candidates(
            data,
            base_url=self.ENDPOINT,
            origin=self.name,
            limit=limit,
        )


class TavilySearchProvider:
    """Optional fallback provider using the Tavily Search API (`TAVILY_API_KEY`)."""

    name = "tavily"
    ENDPOINT = "https://api.tavily.com/search"

    def __init__(self, api_key: str, http_client: SafeHttpClient) -> None:
        self._api_key = api_key
        self.http_client = http_client

    async def search(
        self,
        query: str,
        *,
        limit: int,
        account: AccountCredentials | None = None,
    ) -> list[CandidateDocument]:
        response = await self.http_client.post_json(
            self.ENDPOINT,
            json_body={
                "api_key": self._api_key,
                "query": query,
                "max_results": min(max(limit, 1), 20),
                "search_depth": "basic",
            },
            headers={"Accept": "application/json"},
        )
        if response.status_code >= 400:
            raise RuntimeError(f"Tavily Search returned HTTP {response.status_code}")
        data = json.loads(response.text())
        return _parse_json_candidates(
            data,
            base_url=self.ENDPOINT,
            origin=self.name,
            limit=limit,
        )


def deduplicate_candidates(candidates: list[CandidateDocument], limit: int) -> list[CandidateDocument]:
    """Remove invalid URLs, duplicate canonical URLs, and duplicate title+snippet items."""
    seen_urls: set[str] = set()
    seen_fps: set[str] = set()
    unique: list[CandidateDocument] = []

    for item in candidates:
        resolved = resolve_candidate_url(item.url)
        if not resolved:
            continue
        canonical = normalize_url(resolved)
        if canonical in seen_urls:
            continue
        fp = content_fingerprint(item.title, item.snippet) if (item.title or item.snippet) else ""
        if fp and item.snippet and fp in seen_fps:
            continue

        item.url = strip_fragment(resolved)
        item.canonical_url = normalize_url(resolved)
        item.domain = extract_domain(item.url)
        seen_urls.add(canonical)
        if fp and item.snippet:
            seen_fps.add(fp)
        unique.append(item)
        if len(unique) >= limit:
            break

    return unique


class CompositeSearchEngine:
    """Runs `source.search_url` first, then configured fallback providers transparently."""

    def __init__(
        self,
        http_client: SafeHttpClient,
        fallback_providers: list[SearchProvider] | None = None,
        *,
        max_candidates: int = 30,
        query_param: str = "q",
        min_candidates_before_stop: int = 5,
    ) -> None:
        self.http_client = http_client
        self.fallback_providers = list(fallback_providers or [])
        self.max_candidates = max_candidates
        self.query_param = query_param
        self.min_candidates_before_stop = max(1, min_candidates_before_stop)

    @property
    def provider_signature(self) -> str:
        names = [p.name for p in self.fallback_providers]
        return ",".join(names) if names else "direct-only"

    @property
    def has_fallback_providers(self) -> bool:
        return bool(self.fallback_providers)

    async def _run_provider(
        self,
        provider: SearchProvider,
        query: str,
        *,
        limit: int,
        account: AccountCredentials | None,
    ) -> tuple[list[CandidateDocument], str | None]:
        try:
            items = await provider.search(query, limit=limit, account=account)
            logger.info("Search provider=%s returned %d raw candidate(s)", provider.name, len(items))
            return items, None
        except (UnsafeURLError, TooManyRedirectsError, ResponseTooLargeError) as exc:
            logger.warning("Search provider=%s blocked: %s", provider.name, exc)
            return [], f"{provider.name}: {exc}"
        except httpx.TimeoutException:
            logger.warning("Search provider=%s timed out", provider.name)
            return [], f"{provider.name}: timeout"
        except Exception as exc:
            logger.warning("Search provider=%s failed: %s", provider.name, type(exc).__name__)
            return [], f"{provider.name}: {exc}"

    async def search(
        self,
        processed_query: ProcessedQuery,
        source: SourceHint | None = None,
        account: AccountCredentials | None = None,
        limit: int = 20,
    ) -> list[CandidateDocument]:
        cap = min(max(limit, 1), self.max_candidates)
        providers: list[SearchProvider] = []

        if source is not None:
            providers.append(
                DirectSearchUrlProvider(
                    source.search_url,
                    self.http_client,
                    query_param=self.query_param,
                )
            )
        providers.extend(self.fallback_providers)

        if not providers:
            raise ServiceError(
                code="unsupported",
                message=(
                    "No search provider is configured. Supply `source.search_url` in the request "
                    "or configure SEARCH_PROVIDER_URL, BRAVE_SEARCH_API_KEY, or TAVILY_API_KEY."
                ),
                status_code=501,
            )

        base_query = processed_query.search_string(include_role_terms=False)
        role_query = processed_query.search_string(include_role_terms=True)
        collected: list[CandidateDocument] = []
        errors: list[str] = []
        succeeded_any = False

        for provider in providers:
            use_role_pass = (
                role_query != base_query
                and provider.name != "direct_search_url"
            )
            if use_role_pass:
                base_limit = max(10, (cap * 3) // 5)
                role_limit = max(10, cap // 2)
                # Query with the original query AND role-expanded query so role-specific
                # authoritative pages aren't starved when the base query hits the cap.
                items, err = await self._run_provider(provider, base_query, limit=base_limit, account=account)
                if err is None:
                    succeeded_any = True
                    collected.extend(items)
                else:
                    errors.append(err)

                if err is None:
                    extra, _ = await self._run_provider(
                        provider, role_query, limit=role_limit, account=account
                    )
                    # Interleave base and role-expanded candidates so role-specific
                    # pages aren't truncated off the tail when deduplicating to `cap`.
                    interleaved: list[CandidateDocument] = []
                    for idx in range(max(len(items), len(extra))):
                        if idx < len(items):
                            interleaved.append(items[idx])
                        if idx < len(extra):
                            interleaved.append(extra[idx])
                    collected = collected[: len(collected) - len(items)] + interleaved
            else:
                items, err = await self._run_provider(provider, base_query, limit=cap, account=account)
                if err is None:
                    succeeded_any = True
                    collected.extend(items)
                else:
                    errors.append(err)

            # Merge fallback providers when the primary provider returns too few unique results
            # (never discards useful candidates from the earlier provider).
            deduped = deduplicate_candidates(collected, limit=cap)
            min_target = min(cap, self.min_candidates_before_stop)
            if len(deduped) >= min_target:
                return deduped

        deduped = deduplicate_candidates(collected, limit=cap)
        if deduped:
            return deduped

        if not succeeded_any:
            raise ServiceError(
                code="internal",
                message="All configured search providers failed: " + "; ".join(errors[:3]),
                status_code=502,
            )

        return []
