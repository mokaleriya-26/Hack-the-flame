"""Pytest fixtures for offline tests."""

from __future__ import annotations

import io
import logging
from pathlib import Path
from typing import Iterator

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app


@pytest.fixture()
def test_settings(tmp_path: Path) -> Settings:
    return Settings(
        _env_file=None,  # keep offline tests isolated from local .env keys
        app_env="test",
        data_dir=tmp_path / "data",
        log_dir=tmp_path / "logs",
        log_level="INFO",
    )


@pytest.fixture()
def client(test_settings: Settings) -> Iterator[TestClient]:
    app = create_app(test_settings)
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture()
def flame_log_stream() -> Iterator[io.StringIO]:
    """Capture formatted log lines emitted by the `flame` logger tree."""
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(logging.Formatter("%(levelname)s | %(name)s | %(message)s"))
    logger = logging.getLogger("flame")
    logger.addHandler(handler)
    try:
        yield stream
    finally:
        logger.removeHandler(handler)
