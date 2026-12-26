"""Shared path-keyed initialization lock registry for in-process SQLite coordination.

Synchronizes first-time WAL transition and schema setup across threads and across
multiple store instances pointing at the same database path within one process.
Cross-process coordination relies on SQLite's own locking and `PRAGMA busy_timeout`.
"""

from __future__ import annotations

import os
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

SQLITE_BUSY_TIMEOUT_MS = 5000

_REGISTRY_LOCK = threading.Lock()
_PATH_LOCKS: dict[str, tuple[threading.Lock, int]] = {}


def normalize_db_path(db_path: Path | str) -> str:
    """Return a canonical, OS-appropriate registry key for a SQLite file path."""
    return os.path.normcase(str(Path(db_path).expanduser().resolve()))


@contextmanager
def sqlite_init_lock(db_path: Path | str) -> Iterator[None]:
    """Acquire a ref-counted, per-path lock for SQLite WAL/schema initialization.

    Entries are removed from the registry as soon as the last active waiter/holder
    releases the lock, avoiding unbounded growth without introducing delete races.
    """
    key = normalize_db_path(db_path)
    with _REGISTRY_LOCK:
        entry = _PATH_LOCKS.get(key)
        if entry is None:
            lock = threading.Lock()
            _PATH_LOCKS[key] = (lock, 1)
        else:
            lock, refcount = entry
            _PATH_LOCKS[key] = (lock, refcount + 1)

    lock.acquire()
    try:
        yield
    finally:
        lock.release()
        with _REGISTRY_LOCK:
            current = _PATH_LOCKS.get(key)
            if current is not None:
                cur_lock, refcount = current
                if refcount <= 1:
                    del _PATH_LOCKS[key]
                else:
                    _PATH_LOCKS[key] = (cur_lock, refcount - 1)


def active_lock_count() -> int:
    """Return the number of paths currently held in the registry (for tests)."""
    with _REGISTRY_LOCK:
        return len(_PATH_LOCKS)
