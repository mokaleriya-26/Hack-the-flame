"""Lightweight SQLite cache for fetched pages and extracted slices (no Redis required)."""

from __future__ import annotations

import base64
import json
import logging
import sqlite3
import time
from contextlib import closing
from pathlib import Path
from typing import Any

from app.utils.sqlite_lock import SQLITE_BUSY_TIMEOUT_MS, sqlite_init_lock
from app.utils.url_utils import normalize_url

logger = logging.getLogger("flame.page_cache")


class SQLitePageCache:
    """Stores fetched pages and parsed slices consistently for `/inspect` and `/open`.

    All SQLite errors are caught and logged so cache failures never break requests.
    Authenticated fetches must NEVER be written to this cache.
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
                            CREATE TABLE IF NOT EXISTS page_cache (
                                canonical_url TEXT PRIMARY KEY,
                                payload_json TEXT NOT NULL,
                                expires_at REAL NOT NULL
                            )
                            """
                        )
                        conn.execute(
                            """
                            CREATE TABLE IF NOT EXISTS slice_cache (
                                canonical_url TEXT NOT NULL,
                                slice_id TEXT NOT NULL,
                                payload_json TEXT NOT NULL,
                                expires_at REAL NOT NULL,
                                PRIMARY KEY (canonical_url, slice_id)
                            )
                            """
                        )
                        conn.execute(
                            """
                            CREATE TABLE IF NOT EXISTS page_warnings (
                                canonical_url TEXT PRIMARY KEY,
                                warnings_json TEXT NOT NULL,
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

    def get_page(self, url: str) -> dict[str, Any] | None:
        if not self.enabled:
            return None
        key = normalize_url(url)
        try:
            now = time.time()
            with closing(self._connect()) as conn, conn:
                row = conn.execute(
                    "SELECT payload_json, expires_at FROM page_cache WHERE canonical_url = ?",
                    (key,),
                ).fetchone()
                if row is None:
                    return None
                payload_json, expires_at = row
                if float(expires_at) <= now:
                    conn.execute("DELETE FROM page_cache WHERE canonical_url = ?", (key,))
                    conn.commit()
                    return None
                data = json.loads(payload_json)
                if not isinstance(data, dict) or "body_b64" not in data:
                    return None
                data["body"] = base64.b64decode(data.pop("body_b64"))
                return data
        except Exception as exc:
            logger.warning("Page cache read failed: %s", type(exc).__name__)
            return None

    def set_page(self, url: str, page_data: dict[str, Any]) -> None:
        if not self.enabled:
            return
        key = normalize_url(url)
        try:
            serializable = dict(page_data)
            body = serializable.pop("body", b"")
            serializable["body_b64"] = base64.b64encode(body).decode("ascii")
            encoded = json.dumps(serializable, ensure_ascii=False, separators=(",", ":"))
            expires_at = time.time() + self.ttl_seconds
            with closing(self._connect()) as conn, conn:
                conn.execute(
                    """
                    INSERT INTO page_cache (canonical_url, payload_json, expires_at)
                    VALUES (?, ?, ?)
                    ON CONFLICT(canonical_url) DO UPDATE SET
                        payload_json = excluded.payload_json,
                        expires_at = excluded.expires_at
                    """,
                    (key, encoded, expires_at),
                )
                conn.commit()
        except Exception as exc:
            logger.warning("Page cache write failed: %s", type(exc).__name__)

    def set_page_warnings(self, url: str, warnings: list[dict[str, Any]]) -> None:
        if not self.enabled:
            return
        key = normalize_url(url)
        try:
            expires_at = time.time() + self.ttl_seconds
            encoded = json.dumps(warnings, ensure_ascii=False, separators=(",", ":"))
            with closing(self._connect()) as conn, conn:
                conn.execute(
                    """
                    INSERT INTO page_warnings (canonical_url, warnings_json, expires_at)
                    VALUES (?, ?, ?)
                    ON CONFLICT(canonical_url) DO UPDATE SET
                        warnings_json = excluded.warnings_json,
                        expires_at = excluded.expires_at
                    """,
                    (key, encoded, expires_at),
                )
                conn.commit()
        except Exception as exc:
            logger.warning("Page warnings write failed: %s", type(exc).__name__)

    def get_page_warnings(self, url: str) -> list[dict[str, Any]]:
        if not self.enabled:
            return []
        key = normalize_url(url)
        try:
            now = time.time()
            with closing(self._connect()) as conn, conn:
                row = conn.execute(
                    "SELECT warnings_json, expires_at FROM page_warnings WHERE canonical_url = ?",
                    (key,),
                ).fetchone()
                if row is None:
                    return []
                warnings_json, expires_at = row
                if float(expires_at) <= now:
                    conn.execute("DELETE FROM page_warnings WHERE canonical_url = ?", (key,))
                    conn.commit()
                    return []
                data = json.loads(warnings_json)
                return data if isinstance(data, list) else []
        except Exception as exc:
            logger.warning("Page warnings read failed: %s", type(exc).__name__)
            return []

    def get_slice(self, url: str, slice_id: str) -> dict[str, Any] | None:
        if not self.enabled:
            return None
        key = normalize_url(url)
        try:
            now = time.time()
            with closing(self._connect()) as conn, conn:
                row = conn.execute(
                    "SELECT payload_json, expires_at FROM slice_cache WHERE canonical_url = ? AND slice_id = ?",
                    (key, slice_id),
                ).fetchone()
                if row is None:
                    return None
                payload_json, expires_at = row
                if float(expires_at) <= now:
                    conn.execute(
                        "DELETE FROM slice_cache WHERE canonical_url = ? AND slice_id = ?",
                        (key, slice_id),
                    )
                    conn.commit()
                    return None
                data = json.loads(payload_json)
                if not isinstance(data, dict):
                    return None
                # Merge deduplicated page-level warnings (also stays compatible with legacy rows).
                page_w_row = conn.execute(
                    "SELECT warnings_json, expires_at FROM page_warnings WHERE canonical_url = ?",
                    (key,),
                ).fetchone()
                if page_w_row is not None and float(page_w_row[1]) > now:
                    pw_list = json.loads(page_w_row[0])
                    if isinstance(pw_list, list) and pw_list:
                        existing = list(data.get("warnings") or [])
                        merged = pw_list + existing
                        seen: set[tuple[str, str]] = set()
                        deduped: list[dict[str, Any]] = []
                        for item in merged:
                            if not isinstance(item, dict):
                                continue
                            wk = (str(item.get("code", "")), str(item.get("detail", ""))[:300])
                            if wk not in seen:
                                seen.add(wk)
                                deduped.append(item)
                        data["warnings"] = deduped
                return data
        except Exception as exc:
            logger.warning("Slice cache read failed: %s", type(exc).__name__)
            return None

    def set_slices(self, url: str, slices: list[dict[str, Any]]) -> None:
        if not self.enabled or not slices:
            return
        key = normalize_url(url)
        try:
            expires_at = time.time() + self.ttl_seconds
            with closing(self._connect()) as conn, conn:
                # Replace stale slice set for this page atomically so /inspect and /open match.
                conn.execute("DELETE FROM slice_cache WHERE canonical_url = ?", (key,))
                conn.executemany(
                    """
                    INSERT INTO slice_cache (canonical_url, slice_id, payload_json, expires_at)
                    VALUES (?, ?, ?, ?)
                    """,
                    [
                        (
                            key,
                            str(item["slice_id"]),
                            json.dumps(item, ensure_ascii=False, separators=(",", ":")),
                            expires_at,
                        )
                        for item in slices
                    ],
                )
                conn.commit()
        except Exception as exc:
            logger.warning("Slice cache write failed: %s", type(exc).__name__)
