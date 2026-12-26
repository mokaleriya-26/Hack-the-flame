"""Official response byte limits and lightweight token estimation helpers."""

from __future__ import annotations

import json
import math
from typing import Any

# Official byte limits from https://hack.produck.dev/flame/benchmark
ENDPOINT_BYTE_LIMITS: dict[str, int] = {
    "/find": 65_536,     # 64 KiB
    "/inspect": 65_536,  # 64 KiB
    "/open": 262_144,    # 256 KiB
}


def json_byte_size(payload: Any) -> int:
    """Return the exact UTF-8 byte length of a JSON-serialized payload."""
    encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return len(encoded)


def fits_byte_limit(endpoint: str, payload: Any) -> bool:
    """Check whether a serialized JSON response fits within the official limit."""
    limit = ENDPOINT_BYTE_LIMITS[endpoint]
    return json_byte_size(payload) <= limit


def estimate_tokens(text: str) -> int:
    """Conservative, dependency-free token estimate (~4 characters per token)."""
    if not text:
        return 0
    return max(1, math.ceil(len(text) / 4))
