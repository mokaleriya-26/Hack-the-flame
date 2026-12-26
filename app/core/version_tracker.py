"""Backward-compatible SQLite page version tracking and meaningful-change detection."""

from __future__ import annotations

import hashlib
import json
import logging
import re
import sqlite3
import time
from contextlib import closing
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from app.api.schemas import WarningItem
from app.core.freshness_checker import extract_iso_date, extract_labeled_dates
from app.utils.sqlite_lock import SQLITE_BUSY_TIMEOUT_MS, sqlite_init_lock
from app.utils.url_utils import normalize_url

logger = logging.getLogger("flame.versions")

ChangeKind = Literal[
    "initial",
    "no_change",
    "formatting_only",
    "minor_text",
    "substantive_content",
    "date_or_status_change",
    "numeric_or_table_change",
    "unavailable",
]

_WS_RE = re.compile(r"\s+")
_NUM_RE = re.compile(r"\b\d+(?:[.,]\d+)?%?\b")
_LOT_RE = re.compile(r"\b(?:lot|batch)\s+[A-Z0-9\-]+\b", re.IGNORECASE)
_STATUS_RE = re.compile(r"\b(superseded|amended|repealed|suspended|expired|recalled|deadline|effective)\b", re.IGNORECASE)
_TABLE_LINE_RE = re.compile(r"^\|.*\|$", re.MULTILINE)


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", errors="replace")).hexdigest()


def _normalize_for_diff(text: str) -> str:
    return _WS_RE.sub(" ", (text or "").strip())


def _extract_sensitive_tokens(text: str) -> dict[str, set[str]]:
    return {
        "dates": {d for ds in extract_labeled_dates(text).values() for d in ds}
        | ({d} if (d := extract_iso_date(text)) else set()),
        "numbers": set(_NUM_RE.findall(text or "")),
        "lots": {m.lower() for m in _LOT_RE.findall(text or "")},
        "statuses": {m.lower() for m in _STATUS_RE.findall(text or "")},
        "tables": {line.strip() for line in _TABLE_LINE_RE.findall(text or "")},
    }


def classify_change(previous_text: str, current_text: str) -> tuple[ChangeKind, list[str]]:
    """Classify the difference between two snapshots without overclaiming semantics."""
    if previous_text == current_text:
        return "no_change", []

    prev_norm = _normalize_for_diff(previous_text)
    curr_norm = _normalize_for_diff(current_text)
    if prev_norm == curr_norm:
        return "formatting_only", ["whitespace_or_formatting"]

    prev_sig = _extract_sensitive_tokens(previous_text)
    curr_sig = _extract_sensitive_tokens(current_text)
    details: list[str] = []

    if prev_sig["dates"] != curr_sig["dates"] or prev_sig["statuses"] != curr_sig["statuses"]:
        if prev_sig["dates"] != curr_sig["dates"]:
            details.append("date_changed")
        if prev_sig["statuses"] != curr_sig["statuses"]:
            details.append("status_cue_changed")
        return "date_or_status_change", details

    if (
        prev_sig["tables"] != curr_sig["tables"]
        or prev_sig["numbers"] != curr_sig["numbers"]
        or prev_sig["lots"] != curr_sig["lots"]
    ):
        if prev_sig["tables"] != curr_sig["tables"]:
            details.append("table_changed")
        if prev_sig["numbers"] != curr_sig["numbers"]:
            details.append("numeric_value_changed")
        if prev_sig["lots"] != curr_sig["lots"]:
            details.append("lot_identifier_changed")
        return "numeric_or_table_change", details

    prev_words = set(re.findall(r"[a-z0-9]+", prev_norm.lower()))
    curr_words = set(re.findall(r"[a-z0-9]+", curr_norm.lower()))
    union_len = max(len(prev_words | curr_words), 1)
    jaccard = len(prev_words & curr_words) / union_len
    if jaccard >= 0.85 and abs(len(curr_norm) - len(prev_norm)) < 120:
        return "minor_text", [f"word_overlap={jaccard:.2f}"]
    return "substantive_content", [f"word_overlap={jaccard:.2f}"]


@dataclass(slots=True)
class VersionSnapshot:
    """Single stored historical snapshot of a public page."""

    version_id: str
    canonical_url: str
    content_hash: str
    captured_at: float
    content: str
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class VersionChangeResult:
    """Outcome of recording a page observation or unavailability event."""

    change_kind: ChangeKind
    is_substantive: bool
    version_id: str | None = None
    previous_version_id: str | None = None
    details: list[str] = field(default_factory=list)
    warnings: list[WarningItem] = field(default_factory=list)


class PageVersionTracker:
    """Tracks public webpage snapshots separately from the active cache in SQLite.

    - Uses a dedicated additive `page_versions` table (does not alter cache tables).
    - Never stores authenticated/private pages, credentials, cookies, or auth headers.
    - Never overwrites the last known snapshot when a page becomes unavailable.
    """

    def __init__(
        self,
        db_path: Path,
        *,
        enabled: bool = True,
        max_versions_per_url: int = 20,
        max_snapshot_chars: int = 60_000,
    ) -> None:
        self.db_path = Path(db_path)
        self.enabled = enabled
        self.max_versions_per_url = max(1, max_versions_per_url)
        self.max_snapshot_chars = max(1000, max_snapshot_chars)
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
                            CREATE TABLE IF NOT EXISTS page_versions (
                                version_id TEXT PRIMARY KEY,
                                canonical_url TEXT NOT NULL,
                                content_hash TEXT NOT NULL,
                                normalized_hash TEXT NOT NULL,
                                captured_at REAL NOT NULL,
                                content TEXT NOT NULL,
                                metadata_json TEXT NOT NULL
                            )
                            """
                        )
                        conn.execute(
                            """
                            CREATE INDEX IF NOT EXISTS idx_page_versions_url_time
                            ON page_versions (canonical_url, captured_at DESC)
                            """
                        )
                        conn.commit()
                        self._initialized = True
            return conn
        except Exception:
            conn.close()
            raise

    @staticmethod
    def _sanitize_metadata(metadata: dict[str, Any] | None) -> dict[str, Any]:
        if not metadata:
            return {}
        blocked = {"cookie", "authorization", "password", "username", "account", "api_key", "token"}
        return {
            k: v
            for k, v in metadata.items()
            if k.lower() not in blocked and isinstance(v, (str, int, float, bool, type(None)))
        }

    def get_latest(self, url: str) -> VersionSnapshot | None:
        if not self.enabled:
            return None
        key = normalize_url(url)
        try:
            with closing(self._connect()) as conn, conn:
                row = conn.execute(
                    """
                    SELECT version_id, canonical_url, content_hash, captured_at, content, metadata_json
                    FROM page_versions
                    WHERE canonical_url = ?
                    ORDER BY captured_at DESC
                    LIMIT 1
                    """,
                    (key,),
                ).fetchone()
                if row is None:
                    return None
                return VersionSnapshot(
                    version_id=row[0],
                    canonical_url=row[1],
                    content_hash=row[2],
                    captured_at=float(row[3]),
                    content=row[4],
                    metadata=json.loads(row[5]) if row[5] else {},
                )
        except Exception as exc:
            logger.warning("Version history read failed: %s", type(exc).__name__)
            return None

    def list_versions(self, url: str) -> list[VersionSnapshot]:
        if not self.enabled:
            return []
        key = normalize_url(url)
        try:
            with closing(self._connect()) as conn, conn:
                rows = conn.execute(
                    """
                    SELECT version_id, canonical_url, content_hash, captured_at, content, metadata_json
                    FROM page_versions
                    WHERE canonical_url = ?
                    ORDER BY captured_at DESC
                    """,
                    (key,),
                ).fetchall()
                return [
                    VersionSnapshot(
                        version_id=r[0],
                        canonical_url=r[1],
                        content_hash=r[2],
                        captured_at=float(r[3]),
                        content=r[4],
                        metadata=json.loads(r[5]) if r[5] else {},
                    )
                    for r in rows
                ]
        except Exception as exc:
            logger.warning("Version history list failed: %s", type(exc).__name__)
            return []

    def record_observation(
        self,
        url: str,
        content: str,
        *,
        metadata: dict[str, Any] | None = None,
        is_authenticated: bool = False,
    ) -> VersionChangeResult:
        """Record a public page snapshot and classify changes against the previous version."""
        if not self.enabled or is_authenticated:
            return VersionChangeResult(change_kind="no_change", is_substantive=False)

        key = normalize_url(url)
        bounded_content = (content or "")[: self.max_snapshot_chars]
        content_hash = _sha256(bounded_content)
        normalized_hash = _sha256(_normalize_for_diff(bounded_content))
        safe_meta = self._sanitize_metadata(metadata)
        latest = self.get_latest(url)

        if latest is not None and latest.content_hash == content_hash:
            return VersionChangeResult(
                change_kind="no_change",
                is_substantive=False,
                version_id=latest.version_id,
                previous_version_id=latest.version_id,
            )

        if latest is None:
            change_kind: ChangeKind = "initial"
            details: list[str] = []
            is_substantive = False
            warnings: list[WarningItem] = []
        else:
            change_kind, details = classify_change(latest.content, bounded_content)
            is_substantive = change_kind in {
                "substantive_content",
                "date_or_status_change",
                "numeric_or_table_change",
            }
            if change_kind == "formatting_only":
                # Do not create a new version record for formatting/whitespace-only changes.
                return VersionChangeResult(
                    change_kind="formatting_only",
                    is_substantive=False,
                    version_id=latest.version_id,
                    previous_version_id=latest.version_id,
                    details=details,
                )
            warnings = []
            if is_substantive:
                warnings.append(
                    WarningItem(
                        code="other",
                        detail=(
                            f"Page changed since previous snapshot ({change_kind}: "
                            f"{', '.join(details) or 'content updated'})."
                        )[:300],
                    )
                )

        now = time.time()
        version_id = f"v-{_sha256(f'{key}:{content_hash}:{now}')[:12]}"
        try:
            with closing(self._connect()) as conn, conn:
                conn.execute(
                    """
                    INSERT OR IGNORE INTO page_versions
                        (version_id, canonical_url, content_hash, normalized_hash, captured_at, content, metadata_json)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        version_id,
                        key,
                        content_hash,
                        normalized_hash,
                        now,
                        bounded_content,
                        json.dumps(safe_meta, ensure_ascii=False, separators=(",", ":")),
                    ),
                )
                # Enforce per-URL retention limit (keep newest N).
                conn.execute(
                    """
                    DELETE FROM page_versions
                    WHERE canonical_url = ?
                      AND version_id NOT IN (
                          SELECT version_id FROM page_versions
                          WHERE canonical_url = ?
                          ORDER BY captured_at DESC
                          LIMIT ?
                      )
                    """,
                    (key, key, self.max_versions_per_url),
                )
                conn.commit()
        except Exception as exc:
            logger.warning("Version history write failed: %s", type(exc).__name__)

        return VersionChangeResult(
            change_kind=change_kind,
            is_substantive=is_substantive,
            version_id=version_id,
            previous_version_id=latest.version_id if latest else None,
            details=details,
            warnings=warnings,
        )

    def record_unavailable(self, url: str, reason: str = "Page unavailable") -> VersionChangeResult:
        """Preserve the last known snapshot when a page cannot be currently verified."""
        latest = self.get_latest(url)
        warnings: list[WarningItem] = []
        if latest is not None:
            warnings.append(
                WarningItem(
                    code="partial",
                    detail=f"Current verification failed ({reason}); prior snapshot preserved."[:300],
                )
            )
        return VersionChangeResult(
            change_kind="unavailable",
            is_substantive=False,
            version_id=None,
            previous_version_id=latest.version_id if latest else None,
            details=[reason],
            warnings=warnings,
        )
