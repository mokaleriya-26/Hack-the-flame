"""UTF-8 logging setup with credential redaction."""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Any

_SENSITIVE_KEYS = frozenset(
    {
        "account",
        "username",
        "password",
        "cookie",
        "set-cookie",
        "pass",
        "secret",
        "token",
        "csrf",
        "csrf_token",
        "_csrf",
        "csrfmiddlewaretoken",
        "authenticity_token",
        "session",
        "session_id",
        "sid",
        "authorization",
        "api_key",
        "x-api-key",
        "openai_api_key",
        "gemini_api_key",
        "brave_search_api_key",
        "tavily_api_key",
        "exa_api_key",
    }
)

_SECRET_PATTERN = re.compile(
    r"(?i)\b(authorization)\s*([:=])\s*['\"]?(?:(?:bearer|basic|digest|token)\s+)?[^\s,'\";}]+['\"]?"
    r"|\b(password|set-cookie|cookie|x[-_]api[-_]key|api[_-]?key|csrf[_-]?token|_csrf|"
    r"session[_-]?id|sid|secret|token|pass)\s*([:=])\s*['\"]?[^\s,'\";}]+['\"]?"
)


def _redact_match(match: re.Match[str]) -> str:
    if match.group(1) is not None:
        return f"{match.group(1)}{match.group(2)}[REDACTED]"
    return f"{match.group(3)}{match.group(4)}[REDACTED]"


def redact_mapping(data: dict[str, Any]) -> dict[str, Any]:
    """Return a shallow copy of a mapping with sensitive keys redacted."""
    cleaned: dict[str, Any] = {}
    for key, value in data.items():
        if key.lower() in _SENSITIVE_KEYS:
            cleaned[key] = "[REDACTED]"
        elif isinstance(value, dict):
            cleaned[key] = redact_mapping(value)
        else:
            cleaned[key] = value
    return cleaned


class _RedactingFilter(logging.Filter):
    """Scrub obvious secret assignments from formatted log messages."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            rendered = record.getMessage()
        except Exception:
            return True
        scrubbed = _SECRET_PATTERN.sub(_redact_match, rendered)
        if scrubbed != rendered:
            record.msg = scrubbed
            record.args = ()
        return True


def configure_logging(log_level: str = "INFO", log_dir: Path | None = None) -> logging.Logger:
    """Configure UTF-8 console and optional file logging without duplicate handlers."""
    logger = logging.getLogger("flame")
    logger.setLevel(getattr(logging, log_level.upper(), logging.INFO))
    logger.propagate = False

    if logger.handlers:
        return logger

    formatter = logging.Formatter(
        fmt="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
        datefmt="%Y-%m-%dT%H:%M:%S%z",
    )
    redactor = _RedactingFilter()

    stream_handler = logging.StreamHandler()
    stream_handler.setFormatter(formatter)
    stream_handler.addFilter(redactor)
    logger.addHandler(stream_handler)

    if log_dir is not None:
        log_dir.mkdir(parents=True, exist_ok=True)
        file_handler = logging.FileHandler(log_dir / "app.log", encoding="utf-8")
        file_handler.setFormatter(formatter)
        file_handler.addFilter(redactor)
        logger.addHandler(file_handler)

    return logger
