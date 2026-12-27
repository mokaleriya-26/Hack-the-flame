"""Cross-platform application configuration backed by environment variables."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    """Runtime settings loaded from environment variables and optional `.env`."""

    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    app_name: str = "Hack the Flame Agent Search Engine"
    app_env: Literal["development", "test", "production"] = "development"
    contract_version: str = "agent-search/1"
    enable_evidence_tracing: bool = True

    host: str = "127.0.0.1"
    port: int = Field(default=8000, ge=1, le=65535)
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"

    data_dir: Path = Path("data")
    log_dir: Path = Path("logs")

    request_timeout_seconds: float = Field(default=15.0, gt=0.0, le=120.0)
    search_timeout_seconds: float = Field(default=10.0, gt=0.0, le=60.0)
    max_search_candidates: int = Field(default=30, ge=1, le=100)
    max_fetch_bytes: int = Field(default=16_777_216, ge=1024, le=33_554_432)
    max_redirects: int = Field(default=5, ge=0, le=10)
    max_pagination_pages: int = Field(default=5, ge=1, le=20)
    search_concurrency: int = Field(default=4, ge=1, le=16)
    allow_private_network_urls: bool = False
    playwright_enabled: bool = False
    playwright_timeout_seconds: float = Field(default=15.0, gt=0.0, le=60.0)
    pdf_max_seconds: float = Field(default=15.0, gt=0.5, le=60.0)
    user_agent: str = "FlameAgentSearch/0.1 (+https://github.com/mokaleriya-26/Hack-the-flame)"
    sec_user_agent_contact: str | None = None
    allow_public_fallback_for_direct_source: bool = False

    # Cache & response bounds
    cache_enabled: bool = True
    cache_ttl_seconds: int = Field(default=300, ge=0)
    cache_db_path: Path = Path("data/cache.db")
    max_find_results: int = Field(default=10, ge=1, le=10)
    max_outline_slices: int = Field(default=200, ge=1, le=200)

    # Ranking weights (normalized in BM25RankingEngine)
    rank_weight_relevance: float = Field(default=0.35, ge=0.0)
    rank_weight_role: float = Field(default=0.28, ge=0.0)
    rank_weight_trust: float = Field(default=0.18, ge=0.0)
    rank_weight_freshness: float = Field(default=0.09, ge=0.0)
    rank_weight_quality: float = Field(default=0.05, ge=0.0)
    rank_weight_phrase: float = Field(default=0.05, ge=0.0)
    rank_weight_spam_penalty: float = Field(default=0.35, ge=0.0)

    # Optional fallback search provider (no API key required for direct source.search_url)
    search_provider: Literal["auto", "none", "generic_json", "brave", "tavily", "exa"] = "auto"
    search_provider_url: str | None = None
    search_provider_query_param: str = "q"

    # Secondary discovery & cost/latency guardrails
    secondary_search_enabled: bool = True
    secondary_search_min_candidates: int = Field(default=5, ge=1, le=30)
    secondary_search_min_quality_ratio: float = Field(default=0.40, ge=0.0, le=1.0)
    secondary_search_timeout_seconds: float = Field(default=6.0, gt=0.0, le=60.0)
    role_secondary_search_enabled: bool = False
    exa_comparison_enabled: bool = False
    multihop_enabled: bool = True
    multihop_max_subqueries: int = Field(default=2, ge=0, le=3)
    multihop_time_budget_seconds: float = Field(default=4.0, gt=0.0, le=30.0)

    # Optional external API keys (never required for core functionality)
    openai_api_key: str | None = Field(default=None, repr=False)
    gemini_api_key: str | None = Field(default=None, repr=False)
    brave_search_api_key: str | None = Field(default=None, repr=False)
    tavily_api_key: str | None = Field(default=None, repr=False)
    exa_api_key: str | None = Field(default=None, repr=False)

    def resolve_path(self, path: Path) -> Path:
        """Resolve a configured path relative to the project root if not absolute."""
        return path if path.is_absolute() else (PROJECT_ROOT / path).resolve()

    @property
    def resolved_data_dir(self) -> Path:
        return self.resolve_path(self.data_dir)

    @property
    def resolved_log_dir(self) -> Path:
        return self.resolve_path(self.log_dir)

    @property
    def resolved_cache_db_path(self) -> Path:
        return self.resolve_path(self.cache_db_path)

    def ensure_directories(self) -> None:
        """Create required runtime directories safely on Windows and macOS."""
        self.resolved_data_dir.mkdir(parents=True, exist_ok=True)
        self.resolved_log_dir.mkdir(parents=True, exist_ok=True)


def get_settings() -> Settings:
    """Create a fresh Settings instance from the current environment."""
    return Settings()
