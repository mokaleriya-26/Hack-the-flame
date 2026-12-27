"""Request-scoped, secret-free evidence pipeline tracing."""

from __future__ import annotations

import contextvars
import json
import logging
from typing import Any

logger = logging.getLogger("flame.trace")

_CURRENT_REQUEST_ID: contextvars.ContextVar[str] = contextvars.ContextVar("flame_request_id", default="-")
_TRACING_ENABLED: contextvars.ContextVar[bool] = contextvars.ContextVar("flame_tracing_enabled", default=True)

_SENSITIVE_FIELDS = frozenset(
    {"api_key", "apikey", "authorization", "cookie", "password", "secret", "token", "email", "account"}
)


def set_trace_context(request_id: str, *, enabled: bool = True) -> tuple[contextvars.Token[str], contextvars.Token[bool]]:
    """Bind `request_id` and `enabled` flag for the current async task."""
    return _CURRENT_REQUEST_ID.set(request_id or "-"), _TRACING_ENABLED.set(enabled)


def reset_trace_context(tokens: tuple[contextvars.Token[str], contextvars.Token[bool]]) -> None:
    """Restore previous trace context after request completion."""
    req_tok, en_tok = tokens
    _CURRENT_REQUEST_ID.reset(req_tok)
    _TRACING_ENABLED.reset(en_tok)


def current_request_id() -> str:
    return _CURRENT_REQUEST_ID.get()


def _sanitize_value(val: Any, *, max_len: int = 240) -> Any:
    if isinstance(val, str):
        return val[:max_len] + ("..." if len(val) > max_len else "")
    if isinstance(val, (int, float, bool)) or val is None:
        return val
    if isinstance(val, list):
        return [_sanitize_value(v, max_len=max_len) for v in val[:15]]
    if isinstance(val, dict):
        out: dict[str, Any] = {}
        for k, v in list(val.items())[:20]:
            kl = str(k).lower()
            if any(s in kl for s in _SENSITIVE_FIELDS):
                continue
            out[str(k)] = _sanitize_value(v, max_len=max_len)
        return out
    return str(val)[:max_len]


def trace_event(endpoint: str, stage: str, **fields: Any) -> None:
    """Emit a single structured, secret-free trace line linked by `request_id`."""
    if not _TRACING_ENABLED.get():
        return
    payload = {
        "request_id": _CURRENT_REQUEST_ID.get(),
        "endpoint": endpoint,
        "stage": stage,
        **{k: _sanitize_value(v) for k, v in fields.items() if k.lower() not in _SENSITIVE_FIELDS},
    }
    logger.info("TRACE %s", json.dumps(payload, ensure_ascii=False, separators=(",", ":")))
