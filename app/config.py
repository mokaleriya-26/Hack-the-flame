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

    host: str = "127.0.0.1"
    port: int = Field(default=8000, ge=1, le=65535)
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"

    data_dir: Path = Path("data")
    log_dir: Path = Path("logs")

    request_timeout_seconds: float = Field(default=15.0, gt=0.0, le=120.0)
    user_agent: str = "FlameAgentSearch/0.1 (+https://github.com/mokaleriya-26/Hack-the-flame)"

    # Cache & response bounds (used starting in Phase 3+)
    cache_enabled: bool = True
    cache_ttl_seconds: int = Field(default=300, ge=0)
    cache_db_path: Path = Path("data/cache.db")
    max_find_results: int = Field(default=10, ge=1, le=10)
    max_outline_slices: int = Field(default=200, ge=1, le=200)

    # Optional external API keys (never required for core functionality)
    openai_api_key: str | None = Field(default=None, repr=False)
    gemini_api_key: str | None = Field(default=None, repr=False)
    brave_search_api_key: str | None = Field(default=None, repr=False)
    tavily_api_key: str | None = Field(default=None, repr=False)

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
