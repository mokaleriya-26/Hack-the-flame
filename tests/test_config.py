"""Tests for cross-platform configuration loading."""

from __future__ import annotations

from pathlib import Path

import pytest

from app.config import Settings
from app.utils.logging import redact_mapping


def test_settings_defaults_and_path_resolution(tmp_path: Path) -> None:
    cfg = Settings(data_dir=Path("data"), log_dir=Path("logs"))
    assert cfg.host == "127.0.0.1"
    assert cfg.port == 8000
    assert cfg.contract_version == "agent-search/1"
    assert cfg.resolved_data_dir.is_absolute()
    assert cfg.resolved_log_dir.is_absolute()

    custom = Settings(data_dir=tmp_path / "d", log_dir=tmp_path / "l")
    custom.ensure_directories()
    assert (tmp_path / "d").is_dir()
    assert (tmp_path / "l").is_dir()


def test_settings_respect_env_overrides(monkeypatch: pytest.MonkeyPatch) -> None:  # type: ignore[name-defined]
    monkeypatch.setenv("HOST", "0.0.0.0")
    monkeypatch.setenv("PORT", "8787")
    monkeypatch.setenv("LOG_LEVEL", "DEBUG")

    cfg = Settings()
    assert cfg.host == "0.0.0.0"
    assert cfg.port == 8787
    assert cfg.log_level == "DEBUG"


def test_redact_mapping_masks_nested_secrets() -> None:
    data = {
        "query": "hello",
        "account": {"username": "u", "password": "p", "cookie": "c"},
        "nested": {"api_key": "k", "ok": True},
    }
    redacted = redact_mapping(data)
    assert redacted["query"] == "hello"
    assert redacted["account"] == "[REDACTED]"
    assert redacted["nested"]["api_key"] == "[REDACTED]"
    assert redacted["nested"]["ok"] is True
