"""Lightweight cross-platform SQLite cache for `/find` responses (no Redis required)."""

from __future__ import annotations

import hashlib
import json
import logging
import sqlite3
import time
from contextlib import closing
from pathlib import Path
from typing import Any

from app.utils.sqlite_lock import SQLITE_BUSY_TIMEOUT_MS, sqlite_init_lock

logger = logging.getLogger("flame.cache")


def build_find_cache_key(
    *,
    normalized_query: str,
    role: str | None,
    max_age_days: int | None,
    source_search_url: str | None,
    provider_signature: str,
) -> str:
    """Build a deterministic SHA-256 key that isolates roles, freshness, and source."""
    payload = {
        "q": normalized_query.lower(),
        "role": (role or "").strip().lower(),
        "max_age_days": max_age_days,
        "source": (source_search_url or "").strip(),
        "provider": provider_signature,
    }
    raw = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


class SQLiteSearchCache:
    """TTL-based JSON cache backed by stdlib `sqlite3`.

    All cache errors are caught and logged so cache problems never crash `/find`.
    """

    def __init__(
        self,
        db_path: Path,
        *,
        enabled: bool = True,
        ttl_seconds: int = 300,
    ) -> None:
        self.db_path = Path(db_path)
        self.enabled = enabled and ttl_seconds > 0
        self.ttl_seconds = ttl_seconds
        self._initialized = False

    def _connect(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.db_path), timeout=5.0)
        try:
            conn.execute(f"PRAGMA busy_timeout={SQLITE_BUSY_TIMEOUT_MS};")
            if not self._initialized:
                with sqlite_init_lock(self.db_path):
                    if not self._initialized:
                        conn.execute("PRAGMA journal_mode=WAL;")
                        conn.execute(
                            """
                            CREATE TABLE IF NOT EXISTS search_cache (
                                cache_key TEXT PRIMARY KEY,
                                payload_json TEXT NOT NULL,
                                expires_at REAL NOT NULL
                            )
                            """
                        )
                        conn.commit()
                        self._initialized = True
            return conn
        except Exception:
            conn.close()
            raise

    def get(self, key: str) -> dict[str, Any] | None:
        if not self.enabled:
            return None
        try:
            now = time.time()
            with closing(self._connect()) as conn, conn:
                row = conn.execute(
                    "SELECT payload_json, expires_at FROM search_cache WHERE cache_key = ?",
                    (key,),
                ).fetchone()
                if row is None:
                    return None
                payload_json, expires_at = row
                if float(expires_at) <= now:
                    conn.execute("DELETE FROM search_cache WHERE cache_key = ?", (key,))
                    conn.commit()
                    return None
                data = json.loads(payload_json)
                return data if isinstance(data, dict) else None
        except Exception as exc:
            logger.warning("Search cache read failed (continuing without cache): %s", type(exc).__name__)
            return None

    def set(self, key: str, payload: dict[str, Any]) -> None:
        if not self.enabled:
            return
        try:
            expires_at = time.time() + self.ttl_seconds
            encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
            with closing(self._connect()) as conn, conn:
                conn.execute(
                    """
                    INSERT INTO search_cache (cache_key, payload_json, expires_at)
                    VALUES (?, ?, ?)
                    ON CONFLICT(cache_key) DO UPDATE SET
                        payload_json = excluded.payload_json,
                        expires_at = excluded.expires_at
                    """,
                    (key, encoded, expires_at),
                )
                conn.commit()
        except Exception as exc:
            logger.warning("Search cache write failed (ignoring): %s", type(exc).__name__)

    def clear_expired(self) -> int:
        if not self.enabled:
            return 0
        try:
            with closing(self._connect()) as conn, conn:
                cur = conn.execute("DELETE FROM search_cache WHERE expires_at <= ?", (time.time(),))
                conn.commit()
                return cur.rowcount or 0
        except Exception as exc:
            logger.warning("Search cache cleanup failed: %s", type(exc).__name__)
            return 0
