"""Source discovery adapters, URL normalization, and candidate deduplication."""

from __future__ import annotations

import json
import logging
import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Protocol
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

import httpx
from bs4 import BeautifulSoup

from app.api.schemas import AccountCredentials, SourceHint
from app.core.freshness_checker import extract_iso_date
from app.core.query_planner import LightweightQueryPlanner, extract_bridge_entity, is_subquery_covered
from app.core.query_processor import ProcessedQuery
from app.core.trust_scorer import analyze_source_authenticity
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


def _parse_exa_candidates(
    data: Any,
    *,
    base_url: str,
    origin: str,
    limit: int,
) -> list[CandidateDocument]:
    """Parse Exa `/search` camelCase response items into bounded `CandidateDocument` objects."""
    if not isinstance(data, dict):
        return []
    raw_items = data.get("results")
    if not isinstance(raw_items, list):
        return []

    candidates: list[CandidateDocument] = []
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        raw_url = _first_str(item, ("url", "link", "id"))
        resolved = resolve_candidate_url(raw_url, base_url=base_url)
        if not resolved:
            continue

        title = _first_str(item, ("title", "name")) or extract_domain(resolved)
        highlights_raw = item.get("highlights")
        snippet = ""
        if isinstance(highlights_raw, list):
            parts = [str(h).strip() for h in highlights_raw if isinstance(h, str) and h.strip()]
            if parts:
                snippet = " ... ".join(parts)
        if not snippet:
            snippet = _first_str(item, ("summary", "text", "snippet", "description"))

        raw_date = _first_str(item, ("publishedDate", "published_date", "date"))
        published_date = extract_iso_date(raw_date) if raw_date else None

        meta: dict[str, Any] = {"providers": [origin]}
        author = item.get("author")
        if isinstance(author, str) and author.strip():
            meta["author"] = author.strip()[:120]
        score = item.get("score")
        if isinstance(score, (int, float)) and not isinstance(score, bool):
            meta["provider_score"] = round(float(score), 4)
        if raw_date and not published_date:
            meta["provider_raw_date"] = raw_date[:64]

        candidates.append(
            CandidateDocument(
                url=resolved,
                title=title[:300],
                snippet=snippet[:1200],
                published_date=published_date,
                origin=origin,
                metadata=meta,
            )
        )
        if len(candidates) >= limit:
            break
    return candidates


class ExaSearchProvider:
    """Optional secondary search provider using the Exa Search API (`EXA_API_KEY`)."""

    name = "exa"
    ENDPOINT = "https://api.exa.ai/search"

    def __init__(
        self,
        api_key: str,
        http_client: SafeHttpClient,
        *,
        timeout_seconds: float | None = None,
    ) -> None:
        self._api_key = api_key
        self.http_client = http_client
        self.timeout_seconds = timeout_seconds

    async def search(
        self,
        query: str,
        *,
        limit: int,
        account: AccountCredentials | None = None,
    ) -> list[CandidateDocument]:
        # Never forward benchmark site cookies or log request headers/credentials.
        response = await self.http_client.post_json(
            self.ENDPOINT,
            json_body={
                "query": query,
                "type": "auto",
                "numResults": min(max(limit, 1), 20),
                "contents": {
                    "highlights": {
                        "maxCharacters": 800,
                    }
                },
            },
            headers={
                "Accept": "application/json",
                "x-api-key": self._api_key,
            },
            timeout_seconds=self.timeout_seconds,
        )
        if response.status_code >= 400:
            raise RuntimeError(f"Exa Search returned HTTP {response.status_code}")
        data = json.loads(response.text())
        return _parse_exa_candidates(
            data,
            base_url=self.ENDPOINT,
            origin=self.name,
            limit=limit,
        )


def _merge_candidate_provenance(existing: CandidateDocument, incoming: CandidateDocument) -> None:
    """Merge safe provenance and strongest valid metadata when multiple providers find one URL."""
    providers: list[str] = []
    for source_meta, source_origin in (
        (existing.metadata, existing.origin),
        (incoming.metadata, incoming.origin),
    ):
        existing_list = source_meta.get("providers") if isinstance(source_meta, dict) else None
        if isinstance(existing_list, list):
            for p in existing_list:
                if isinstance(p, str) and p and p not in providers:
                    providers.append(p)
        if source_origin and source_origin != "unknown" and source_origin not in providers:
            providers.append(source_origin)
    if providers:
        existing.metadata["providers"] = providers
        existing.metadata["provider_count"] = len(providers)

    existing_auth = analyze_source_authenticity(existing.url, title=existing.title, snippet=existing.snippet)
    incoming_auth = analyze_source_authenticity(incoming.url, title=incoming.title, snippet=incoming.snippet)

    # Preserve canonical/primary metadata; fill gaps cleanly without destructive overwrites.
    existing_domain = extract_domain(existing.url)
    if (not existing.title or existing.title.lower() == existing_domain) and incoming.title:
        existing.title = incoming.title
    if not existing.published_date and incoming.published_date:
        existing.published_date = incoming.published_date
    if not existing.last_modified and incoming.last_modified:
        existing.last_modified = incoming.last_modified
    if not existing.body_text and incoming.body_text:
        existing.body_text = incoming.body_text

    # Keep the richer bounded snippet unless a suspicious/mirror item tries to overwrite a canonical one.
    allow_snippet_upgrade = not (
        existing_auth.is_canonical_official and (incoming_auth.is_suspicious or incoming_auth.kind == "mirror")
    )
    if allow_snippet_upgrade and len(incoming.snippet.strip()) > len(existing.snippet.strip()) + 20:
        existing.snippet = incoming.snippet[:1200]

    # Merge safe non-sensitive scalar metadata keys not already set.
    _blocked_meta = {"api_key", "x-api-key", "authorization", "cookie", "token", "secret", "password", "providers", "provider_count"}
    for key, val in (incoming.metadata or {}).items():
        if key.lower() in _blocked_meta or key in existing.metadata:
            continue
        if isinstance(val, (str, int, float, bool)):
            existing.metadata[key] = val[:160] if isinstance(val, str) else val


def deduplicate_candidates(candidates: list[CandidateDocument], limit: int) -> list[CandidateDocument]:
    """Deduplicate by canonical URL and fingerprint while merging multi-provider provenance."""
    seen_urls: dict[str, CandidateDocument] = {}
    seen_fps: dict[str, CandidateDocument] = {}
    unique: list[CandidateDocument] = []

    for item in candidates:
        resolved = resolve_candidate_url(item.url)
        if not resolved:
            continue
        canonical = normalize_url(resolved)
        if canonical in seen_urls:
            _merge_candidate_provenance(seen_urls[canonical], item)
            continue
        fp = content_fingerprint(item.title, item.snippet) if (item.title or item.snippet) else ""
        if fp and item.snippet and fp in seen_fps:
            _merge_candidate_provenance(seen_fps[fp], item)
            continue

        if len(unique) >= limit:
            continue

        item.url = strip_fragment(resolved)
        item.canonical_url = canonical
        item.domain = extract_domain(item.url)
        if item.origin and item.origin != "unknown" and "providers" not in item.metadata:
            item.metadata["providers"] = [item.origin]
        seen_urls[canonical] = item
        if fp and item.snippet:
            seen_fps[fp] = item
        unique.append(item)

    return unique


_PRIMARY_SEEKING_TERMS = frozenset(
    {
        "documentation", "docs", "reference", "specification", "spec", "official",
        "manual", "api", "rfc", "iso", "ieee", "cve", "statute", "regulation",
        "filing", "10-k", "10-q", "advisory", "recall",
        "holding", "opinion", "annual", "release", "releases", "chronology",
        "lts", "medals", "census", "laureate", "laureates", "pep",
    }
)


def _assess_pool_quality(
    deduped: list[CandidateDocument],
    *,
    min_target: int,
    min_quality_ratio: float,
    processed_query: ProcessedQuery | None = None,
) -> tuple[bool, str]:
    """Return `(is_sufficient, reason)` by evaluating the top 5 results (avoids dilution by ranks 6-20)."""
    if not deduped:
        return False, "empty_pool"
    if len(deduped) < min_target:
        return False, f"insufficient_candidates({len(deduped)}<{min_target})"

    # Evaluate the top 5 results that actually dominate ranking and /inspect calls.
    top = deduped[:5]
    clean_count = 0
    canonical_count = 0
    for item in top:
        auth = analyze_source_authenticity(item.url, title=item.title, snippet=item.snippet)
        if not auth.is_suspicious and auth.kind != "mirror":
            clean_count += 1
        if auth.is_canonical_official:
            canonical_count += 1
    ratio = clean_count / len(top)
    if clean_count == 0:
        return False, "no_clean_sources"
    if ratio < min_quality_ratio:
        return False, f"low_quality_ratio({ratio:.2f}<{min_quality_ratio:.2f})"
    if processed_query is not None and canonical_count == 0:
        q_tokens = {t.lower() for t in processed_query.query_terms}
        if q_tokens & _PRIMARY_SEEKING_TERMS:
            return False, "no_canonical_primary_for_official_query"
    return True, "sufficient"


def _lacks_role_diversity(
    deduped: list[CandidateDocument],
    processed_query: ProcessedQuery,
) -> bool:
    """Return True when top results collapse onto a single narrow topic mismatched to the active role."""
    if not processed_query.role or not processed_query.expanded_terms or len(deduped) < 2:
        return False
    role_l = processed_query.role.lower()
    is_security = any(k in role_l for k in ("security", "infosec", "appsec", "ciso", "compliance"))
    is_engineering = any(k in role_l for k in ("engineer", "developer", "backend", "software", "architect", "devops", "sre"))
    is_commercial = any(k in role_l for k in ("sales", "finance", "financial", "billing", "procurement", "buyer", "pricing", "cfo"))
    top = deduped[:5]

    if is_security or is_engineering:
        pricing_like = sum(
            1 for c in top
            if re.search(r"/(?:pricing|plans|billing|cost)(?:/|$|\?)", (c.url or "").lower())
            or "pricing" in (c.title or "").lower()
        )
        if pricing_like >= max(2, len(top) - 1):
            # Security roles specifically require security/isolation/advisory docs (not just runtime/limits).
            role_markers = (
                ("security", "isolation", "sandbox", "advisory", "cve", "compliance", "vulnerability")
                if is_security
                else ("limits", "quota", "runtime", "specification", "documentation", "latency", "benchmark")
            )
            has_role_hit = any(
                any(term in f"{c.url} {c.title}".lower() for term in role_markers)
                for c in top
            )
            return not has_role_hit

    if is_commercial:
        docs_like = sum(
            1 for c in top
            if re.search(r"/(?:docs?|reference|security|limits|runtime|architecture)(?:/|$|\?)", (c.url or "").lower())
        )
        if docs_like >= max(2, len(top) - 1):
            has_commercial_hit = any(
                any(term in f"{c.url} {c.title}".lower() for term in ("pricing", "plans", "billing", "enterprise", "cost", "tier", "quote"))
                for c in top
            )
            return not has_commercial_hit

    # General role-term coverage check across ALL roles (legal, journalist, investor,
    # medical, disaster, festival, local official, security, engineering, finance, etc.).
    # Triggers only when top results have zero matches to any role-expanded query term
    # AND lack canonical official primary sources (avoids redundant calls when official
    # docs already satisfy the query, e.g. FastAPI docs for an engineering query).
    expanded_low = [t.strip().lower() for t in processed_query.expanded_terms if len(t.strip()) >= 3]
    if expanded_low:
        has_canonical = any(
            analyze_source_authenticity(c.url, title=c.title, snippet=c.snippet).is_canonical_official
            for c in top
        )
        if has_canonical:
            return False
        has_any_role_term = any(
            any(
                re.search(rf"\b{re.escape(term)}\b", f"{c.url} {c.title} {c.snippet}".lower())
                for term in expanded_low
            )
            for c in top
        )
        if not has_any_role_term:
            return True

    return False


class CompositeSearchEngine:
    """Runs `source.search_url` (isolated) OR primary/secondary public fallback providers conditionally."""

    def __init__(
        self,
        http_client: SafeHttpClient,
        fallback_providers: list[SearchProvider] | None = None,
        *,
        max_candidates: int = 30,
        query_param: str = "q",
        min_candidates_before_stop: int = 5,
        secondary_search_enabled: bool = True,
        secondary_min_quality_ratio: float = 0.40,
        enable_role_secondary_search: bool = False,
        comparison_mode: bool = False,
        multihop_enabled: bool = True,
        multihop_max_subqueries: int = 2,
        multihop_time_budget_seconds: float = 4.0,
        allow_public_fallback_for_direct_source: bool = False,
    ) -> None:
        self.http_client = http_client
        self.fallback_providers = list(fallback_providers or [])
        self.max_candidates = max_candidates
        self.query_param = query_param
        self.min_candidates_before_stop = max(1, min_candidates_before_stop)
        self.secondary_search_enabled = secondary_search_enabled
        self.secondary_min_quality_ratio = max(0.0, min(1.0, secondary_min_quality_ratio))
        self.enable_role_secondary_search = enable_role_secondary_search
        self.comparison_mode = comparison_mode
        self.multihop_enabled = multihop_enabled
        self.multihop_max_subqueries = max(0, min(multihop_max_subqueries, 3))
        self.multihop_time_budget_seconds = max(0.5, multihop_time_budget_seconds)
        self.allow_public_fallback_for_direct_source = allow_public_fallback_for_direct_source
        self.query_planner = LightweightQueryPlanner(max_subqueries=self.multihop_max_subqueries)

    @property
    def provider_signature(self) -> str:
        names = [p.name for p in self.fallback_providers]
        base = ",".join(names) if names else "direct-only"
        flags: list[str] = []
        if self.enable_role_secondary_search:
            flags.append("role2")
        if self.comparison_mode:
            flags.append("cmp")
        if not self.secondary_search_enabled:
            flags.append("nosec")
        if not self.multihop_enabled:
            flags.append("nomh")
        return f"{base}|{'+'.join(flags)}" if flags else base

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
            # P0.1: Strict isolation — never silently mix public providers into an explicit
            # `source.search_url` sandbox search unless explicitly opted in.
            if self.allow_public_fallback_for_direct_source:
                providers.extend(self.fallback_providers)
        else:
            providers.extend(self.fallback_providers)

        if not providers:
            raise ServiceError(
                code="unsupported",
                message=(
                    "No search provider is configured. Supply `source.search_url` in the request "
                    "or configure SEARCH_PROVIDER_URL, BRAVE_SEARCH_API_KEY, TAVILY_API_KEY, or EXA_API_KEY."
                ),
                status_code=501,
            )

        base_query = processed_query.search_string(include_role_terms=False)
        role_query = processed_query.search_string(include_role_terms=True)
        collected: list[CandidateDocument] = []
        errors: list[str] = []
        succeeded_any = False
        providers_called: list[str] = []
        stop_reason = "exhausted"

        deduped_result: list[CandidateDocument] = []
        for idx_p, provider in enumerate(providers):
            providers_called.append(provider.name)
            use_role_pass = (
                self.enable_role_secondary_search
                and role_query != base_query
                and provider.name != "direct_search_url"
            )
            if use_role_pass:
                base_limit = max(10, (cap * 3) // 5)
                role_limit = max(10, cap // 2)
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
                    if idx_p > 0 and collected and items:
                        # Interleave secondary-provider recoveries (e.g. Exa) with primary
                        # results so canonical recoveries are never truncated off past `cap`.
                        interleaved_p: list[CandidateDocument] = []
                        for idx_i in range(max(len(collected), len(items))):
                            if idx_i < len(items):
                                interleaved_p.append(items[idx_i])
                            if idx_i < len(collected):
                                interleaved_p.append(collected[idx_i])
                        collected = interleaved_p
                    else:
                        collected.extend(items)
                else:
                    errors.append(err)

            deduped = deduplicate_candidates(collected, limit=cap)
            min_target = min(cap, self.min_candidates_before_stop)
            has_more = idx_p + 1 < len(providers)

            if self.comparison_mode and has_more:
                stop_reason = "comparison_mode"
                continue

            if not self.secondary_search_enabled and succeeded_any and deduped:
                stop_reason = "secondary_disabled"
                deduped_result = deduped
                break

            sufficient, reason = _assess_pool_quality(
                deduped,
                min_target=min_target,
                min_quality_ratio=self.secondary_min_quality_ratio,
                processed_query=processed_query,
            )
            if sufficient:
                stop_reason = reason
                deduped_result = deduped
                break
            stop_reason = reason

        if not deduped_result:
            deduped_result = deduplicate_candidates(collected, limit=cap)

        # Bounded SEC EDGAR filing discovery for financial/10-K/10-Q queries when no sec.gov
        # filing already appears in top results (strictly skipped for direct `source.search_url`).
        if (
            succeeded_any
            and source is None
            and account is None
            and self.http_client.sec_user_agent_contact
            and not any("sec.gov" in (c.url or "").lower() for c in deduped_result[:5])
        ):
            from app.core.sec_edgar import SecEdgarSearchProvider, is_sec_financial_query

            if is_sec_financial_query(base_query):
                sec_provider = SecEdgarSearchProvider(self.http_client, timeout_seconds=4.5)
                sec_items = await sec_provider.search(base_query, limit=3)
                if sec_items:
                    providers_called.append(sec_provider.name)
                    interleaved_sec: list[CandidateDocument] = []
                    for idx_s in range(max(len(collected), len(sec_items))):
                        if idx_s < len(sec_items):
                            interleaved_sec.append(sec_items[idx_s])
                        if idx_s < len(collected):
                            interleaved_sec.append(collected[idx_s])
                    collected = interleaved_sec
                    deduped_result = deduplicate_candidates(collected, limit=cap)
                    stop_reason = f"{stop_reason}+sec_edgar"

        # P1.2: Conditional bounded role-aware discovery when primary results collapse onto a
        # narrow non-role topic (e.g. pricing-only results for engineering/security roles).
        if (
            succeeded_any
            and providers
            and source is None
            and not self.enable_role_secondary_search
            and len(providers_called) == 1
            and role_query != base_query
            and _lacks_role_diversity(deduped_result, processed_query)
        ):
            role_targeted = processed_query.search_string(include_role_terms=True, max_role_terms=2)
            extra_role, role_err = await self._run_provider(
                providers[0], role_targeted, limit=max(5, min(10, cap // 2)), account=account
            )
            if role_err is None and extra_role:
                for it in extra_role:
                    it.metadata.setdefault("retrieval_step", "role_diversity")
                # Interleave so new role-relevant docs aren't pushed past `cap`.
                interleaved_r: list[CandidateDocument] = []
                for idx_r in range(max(len(collected), len(extra_role))):
                    if idx_r < len(collected):
                        interleaved_r.append(collected[idx_r])
                    if idx_r < len(extra_role):
                        interleaved_r.append(extra_role[idx_r])
                collected = interleaved_r
                deduped_result = deduplicate_candidates(collected, limit=cap)
                stop_reason = f"{stop_reason}+role_diversity"

        # Bounded gap-driven multi-hop subquery retrieval (runs ONLY for multi-hop plans
        # whose subqueries are not already covered by the primary pool).
        if self.multihop_enabled and succeeded_any and providers:
            plan = self.query_planner.plan(processed_query)
            if plan.is_multi_hop and plan.subqueries:
                missing_sqs = [
                    sq for sq in plan.subqueries if not is_subquery_covered(sq, deduped_result)
                ]
                if missing_sqs:
                    mh_provider = providers[0]
                    started_mh = time.monotonic()
                    sub_limit = max(5, min(10, cap // 2))
                    for item in collected:
                        item.metadata.setdefault("retrieval_step", "primary")
                    seen_mh_queries: set[str] = {base_query.lower()}
                    bridge_entity: str | None = None
                    for sq in missing_sqs[: self.multihop_max_subqueries]:
                        if time.monotonic() - started_mh >= self.multihop_time_budget_seconds:
                            break
                        effective_q = sq.query
                        step_label = "subquery"
                        if sq.reason == "bridge_outer_hop" and bridge_entity:
                            effective_q = f"{bridge_entity} {sq.query}".strip()[:180]
                            step_label = "bridge_hop2"
                        q_key = effective_q.lower()
                        if q_key in seen_mh_queries:
                            continue
                        seen_mh_queries.add(q_key)
                        sq_items, sq_err = await self._run_provider(
                            mh_provider, effective_q, limit=sub_limit, account=account
                        )
                        if (sq_err is not None or not sq_items) and len(providers) > 1:
                            if time.monotonic() - started_mh < self.multihop_time_budget_seconds:
                                fb_items, fb_err = await self._run_provider(
                                    providers[1], effective_q, limit=sub_limit, account=account
                                )
                                if fb_err is None and fb_items:
                                    sq_items, sq_err = fb_items, None
                        if sq_err is None and sq_items:
                            if sq.reason == "bridge_inner_hop" and bridge_entity is None:
                                bridge_entity = extract_bridge_entity(
                                    sq_items, exclude_text=processed_query.normalized_query
                                )
                            for it in sq_items:
                                it.metadata.setdefault("retrieval_step", step_label)
                                it.metadata.setdefault("subquery", effective_q)
                                if step_label == "bridge_hop2" and bridge_entity:
                                    it.metadata.setdefault("bridge_entity", bridge_entity)
                            # Interleave subquery recoveries with primary results so multi-hop
                            # evidence is never truncated off past `cap`.
                            interleaved_mh: list[CandidateDocument] = []
                            for idx_m in range(max(len(collected), len(sq_items))):
                                if idx_m < len(collected):
                                    interleaved_mh.append(collected[idx_m])
                                if idx_m < len(sq_items):
                                    interleaved_mh.append(sq_items[idx_m])
                            collected = interleaved_mh
                    deduped_result = deduplicate_candidates(collected, limit=cap)
                    stop_reason = f"{stop_reason}+multihop({len(missing_sqs)})"

        logger.info(
            "Search completed providers=%s raw=%d deduped=%d reason=%s",
            providers_called, len(collected), len(deduped_result), stop_reason,
        )
        if deduped_result:
            return deduped_result

        if not succeeded_any:
            raise ServiceError(
                code="internal",
                message="All configured search providers failed: " + "; ".join(errors[:3]),
                status_code=502,
            )

        return []
