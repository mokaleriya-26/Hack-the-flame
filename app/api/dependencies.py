"""FastAPI dependency providers for injecting configured services into routes."""

from __future__ import annotations

from fastapi import Request

from app.config import Settings
from app.core.browser_manager import PlaywrightBrowserManager, is_playwright_available
from app.core.content_extractor import StructuredContentExtractor
from app.core.evidence_verifier import DefaultEvidenceVerifier
from app.core.freshness_checker import DefaultFreshnessChecker
from app.core.query_processor import SmartQueryProcessor
from app.core.ranking_engine import BM25RankingEngine, RankingWeights
from app.core.search_engine import (
    BraveSearchProvider,
    CompositeSearchEngine,
    ConfigurableJsonSearchProvider,
    ExaSearchProvider,
    SearchProvider,
    TavilySearchProvider,
)
from app.core.security_filter import PromptInjectionFilter
from app.core.source_comparator import SourceComparator
from app.core.spam_detector import SpamDetector
from app.core.trust_scorer import TrustScorer
from app.core.version_tracker import PageVersionTracker
from app.core.webpage_fetcher import SafeWebpageFetcher
from app.services.find_service import FindService
from app.services.inspect_service import InspectService
from app.services.open_service import OpenService
from app.utils.cache import SQLiteSearchCache
from app.utils.page_cache import SQLitePageCache
from app.utils.safe_http import SafeHttpClient


def build_fallback_providers(settings: Settings, http_client: SafeHttpClient) -> list[SearchProvider]:
    """Assemble optional fallback search providers from environment configuration."""
    mode = settings.search_provider
    if mode == "none":
        return []

    providers: list[SearchProvider] = []
    if mode in {"auto", "generic_json"} and settings.search_provider_url:
        providers.append(
            ConfigurableJsonSearchProvider(
                settings.search_provider_url,
                http_client,
                query_param=settings.search_provider_query_param,
            )
        )
    if mode in {"auto", "brave"} and settings.brave_search_api_key:
        providers.append(BraveSearchProvider(settings.brave_search_api_key, http_client))
    if mode in {"auto", "tavily"} and settings.tavily_api_key:
        providers.append(TavilySearchProvider(settings.tavily_api_key, http_client))
    if mode in {"auto", "exa"} and settings.exa_api_key:
        providers.append(
            ExaSearchProvider(
                settings.exa_api_key,
                http_client,
                timeout_seconds=settings.secondary_search_timeout_seconds if mode == "auto" else None,
            )
        )
    return providers


def has_fallback_search_provider(settings: Settings) -> bool:
    """Return True when at least one non-request fallback search provider is configured."""
    if settings.search_provider == "none":
        return False
    return bool(
        (settings.search_provider in {"auto", "generic_json"} and settings.search_provider_url)
        or (settings.search_provider in {"auto", "brave"} and settings.brave_search_api_key)
        or (settings.search_provider in {"auto", "tavily"} and settings.tavily_api_key)
        or (settings.search_provider in {"auto", "exa"} and settings.exa_api_key)
    )


def _build_safe_http(settings: Settings, timeout_seconds: float) -> SafeHttpClient:
    return SafeHttpClient(
        timeout_seconds=timeout_seconds,
        max_bytes=settings.max_fetch_bytes,
        max_redirects=settings.max_redirects,
        user_agent=settings.user_agent,
        sec_user_agent_contact=settings.sec_user_agent_contact,
        allow_private=settings.allow_private_network_urls,
    )


def _build_page_cache(settings: Settings) -> SQLitePageCache:
    return SQLitePageCache(
        settings.resolved_cache_db_path,
        enabled=settings.cache_enabled,
        ttl_seconds=settings.cache_ttl_seconds,
    )


def _build_browser_manager(settings: Settings) -> PlaywrightBrowserManager | None:
    if not settings.playwright_enabled or not is_playwright_available():
        return None
    return PlaywrightBrowserManager(
        timeout_seconds=settings.playwright_timeout_seconds,
        max_html_bytes=settings.max_fetch_bytes,
        allow_private=settings.allow_private_network_urls,
        user_agent=settings.user_agent,
    )


def _build_version_tracker(settings: Settings) -> PageVersionTracker:
    return PageVersionTracker(
        settings.resolved_cache_db_path,
        enabled=settings.cache_enabled,
    )


def get_app_settings(request: Request) -> Settings:
    return request.app.state.settings


def get_find_service(request: Request) -> FindService:
    settings: Settings = request.app.state.settings
    http_client = _build_safe_http(settings, settings.search_timeout_seconds)
    fallback_providers = build_fallback_providers(settings, http_client)
    search_engine = CompositeSearchEngine(
        http_client=http_client,
        fallback_providers=fallback_providers,
        max_candidates=settings.max_search_candidates,
        query_param=settings.search_provider_query_param,
        min_candidates_before_stop=settings.secondary_search_min_candidates,
        secondary_search_enabled=settings.secondary_search_enabled,
        secondary_min_quality_ratio=settings.secondary_search_min_quality_ratio,
        enable_role_secondary_search=settings.role_secondary_search_enabled,
        comparison_mode=settings.exa_comparison_enabled,
        multihop_enabled=settings.multihop_enabled,
        multihop_max_subqueries=settings.multihop_max_subqueries,
        multihop_time_budget_seconds=settings.multihop_time_budget_seconds,
        allow_public_fallback_for_direct_source=settings.allow_public_fallback_for_direct_source,
    )
    weights = RankingWeights(
        relevance=settings.rank_weight_relevance,
        role=settings.rank_weight_role,
        trust=settings.rank_weight_trust,
        freshness=settings.rank_weight_freshness,
        quality=settings.rank_weight_quality,
        phrase=settings.rank_weight_phrase,
        spam_penalty=settings.rank_weight_spam_penalty,
    )
    ranking_engine = BM25RankingEngine(
        weights=weights,
        trust_scorer=TrustScorer(),
        freshness_checker=DefaultFreshnessChecker(),
        spam_detector=SpamDetector(penalty_weight=weights.spam_penalty),
    )
    cache = SQLiteSearchCache(
        settings.resolved_cache_db_path,
        enabled=settings.cache_enabled,
        ttl_seconds=settings.cache_ttl_seconds,
    )
    return FindService(
        query_processor=SmartQueryProcessor(),
        search_engine=search_engine,
        ranking_engine=ranking_engine,
        cache=cache,
        security_filter=PromptInjectionFilter(),
        source_comparator=SourceComparator(),
        max_results=settings.max_find_results,
        max_candidates=settings.max_search_candidates,
    )


def get_inspect_service(request: Request) -> InspectService:
    settings: Settings = request.app.state.settings
    page_cache = _build_page_cache(settings)
    fetcher = SafeWebpageFetcher(
        http_client=_build_safe_http(settings, settings.request_timeout_seconds),
        cache=page_cache,
        browser_manager=_build_browser_manager(settings),
        max_pagination_pages=settings.max_pagination_pages,
    )
    return InspectService(
        fetcher=fetcher,
        extractor=StructuredContentExtractor(pdf_max_seconds=settings.pdf_max_seconds),
        security_filter=PromptInjectionFilter(),
        page_cache=page_cache,
        version_tracker=_build_version_tracker(settings),
        max_slices=settings.max_outline_slices,
    )


def get_open_service(request: Request) -> OpenService:
    settings: Settings = request.app.state.settings
    page_cache = _build_page_cache(settings)
    fetcher = SafeWebpageFetcher(
        http_client=_build_safe_http(settings, settings.request_timeout_seconds),
        cache=page_cache,
        browser_manager=_build_browser_manager(settings),
        max_pagination_pages=settings.max_pagination_pages,
    )
    return OpenService(
        fetcher=fetcher,
        extractor=StructuredContentExtractor(pdf_max_seconds=settings.pdf_max_seconds),
        evidence_verifier=DefaultEvidenceVerifier(),
        freshness_checker=DefaultFreshnessChecker(),
        security_filter=PromptInjectionFilter(),
        page_cache=page_cache,
    )
