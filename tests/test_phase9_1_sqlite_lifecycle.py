"""Phase 9.1: SQLite connection-lifecycle and cross-platform cleanup regression tests.

Verifies explicit closing on normal paths and exceptions, WAL mode, Unicode paths,
concurrent multi-threaded access, persistence across reopen, and immediate temp-dir
removal (no WinError 32 handle leaks) without sleeps, retries, or forced gc.
"""

from __future__ import annotations

import shutil
import sqlite3
import tempfile
import threading
from contextlib import closing
from pathlib import Path

import pytest

from app.core.version_tracker import PageVersionTracker
from app.utils.cache import SQLiteSearchCache
from app.utils.page_cache import SQLitePageCache


class _TrackingConnection:
    """Thin proxy around a real sqlite3.Connection that records close() calls."""

    def __init__(self, real: sqlite3.Connection) -> None:
        self._real = real
        self.closed = False

    def execute(self, *args, **kwargs):  # type: ignore[no-untyped-def]
        return self._real.execute(*args, **kwargs)

    def executemany(self, *args, **kwargs):  # type: ignore[no-untyped-def]
        return self._real.executemany(*args, **kwargs)

    def commit(self) -> None:
        self._real.commit()

    def rollback(self) -> None:
        self._real.rollback()

    def close(self) -> None:
        self.closed = True
        self._real.close()

    def __enter__(self) -> _TrackingConnection:
        self._real.__enter__()
        return self

    def __exit__(self, exc_type, exc, tb) -> bool | None:  # type: ignore[no-untyped-def]
        return self._real.__exit__(exc_type, exc, tb)


def test_sqlite_connections_closed_on_success_for_all_stores(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    tracked: list[_TrackingConnection] = []
    real_connect = sqlite3.connect

    def _spy_connect(*args, **kwargs):  # type: ignore[no-untyped-def]
        proxy = _TrackingConnection(real_connect(*args, **kwargs))
        tracked.append(proxy)
        return proxy

    monkeypatch.setattr(sqlite3, "connect", _spy_connect)

    db = tmp_path / "lifecycle.db"
    sc = SQLiteSearchCache(db, enabled=True, ttl_seconds=60)
    sc.set("k1", {"results": [1, 2]})
    assert sc.get("k1") == {"results": [1, 2]}
    sc.clear_expired()

    pc = SQLitePageCache(db, enabled=True, ttl_seconds=60)
    pc.set_page("https://example.org/p", {"body": b"hello", "status_code": 200})
    assert pc.get_page("https://example.org/p")["body"] == b"hello"
    pc.set_slices("https://example.org/p", [{"slice_id": "s1", "content": "hi"}])
    assert pc.get_slice("https://example.org/p", "s1")["content"] == "hi"

    vt = PageVersionTracker(db, enabled=True)
    res = vt.record_observation("https://example.org/p", "Version one text")
    assert res.change_kind == "initial"
    assert vt.get_latest("https://example.org/p") is not None
    assert len(vt.list_versions("https://example.org/p")) == 1

    assert len(tracked) >= 10
    assert all(c.closed for c in tracked), f"{sum(not c.closed for c in tracked)} leaked connection(s)"


def test_sqlite_connections_closed_on_query_and_init_exceptions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tracked: list[_TrackingConnection] = []
    real_connect = sqlite3.connect

    class _ExplodingQueryConn(_TrackingConnection):
        def execute(self, sql, *args, **kwargs):  # type: ignore[no-untyped-def]
            if "SELECT" in str(sql).upper():
                raise sqlite3.OperationalError("simulated query failure")
            return super().execute(sql, *args, **kwargs)

    def _spy_query_fail(*args, **kwargs):  # type: ignore[no-untyped-def]
        proxy = _ExplodingQueryConn(real_connect(*args, **kwargs))
        tracked.append(proxy)
        return proxy

    monkeypatch.setattr(sqlite3, "connect", _spy_query_fail)
    db1 = tmp_path / "err_query.db"
    assert SQLiteSearchCache(db1).get("k") is None
    assert SQLitePageCache(db1).get_page("https://example.org/a") is None
    assert SQLitePageCache(db1).get_slice("https://example.org/a", "s1") is None
    assert PageVersionTracker(db1).get_latest("https://example.org/a") is None
    assert PageVersionTracker(db1).list_versions("https://example.org/a") == []
    assert len(tracked) == 5
    assert all(c.closed for c in tracked)

    # Simulate failure inside _connect() during WAL/schema init.
    init_tracked: list[_TrackingConnection] = []

    class _ExplodingInitConn(_TrackingConnection):
        def execute(self, sql, *args, **kwargs):  # type: ignore[no-untyped-def]
            if "CREATE TABLE" in str(sql).upper():
                raise sqlite3.OperationalError("simulated init failure")
            return super().execute(sql, *args, **kwargs)

    def _spy_init_fail(*args, **kwargs):  # type: ignore[no-untyped-def]
        proxy = _ExplodingInitConn(real_connect(*args, **kwargs))
        init_tracked.append(proxy)
        return proxy

    monkeypatch.setattr(sqlite3, "connect", _spy_init_fail)
    db2 = tmp_path / "err_init.db"
    assert SQLiteSearchCache(db2).get("k") is None
    assert SQLitePageCache(db2).get_page("https://example.org/a") is None
    assert PageVersionTracker(db2).get_latest("https://example.org/a") is None
    assert len(init_tracked) == 3
    assert all(c.closed for c in init_tracked)


def test_sqlite_wal_mode_unicode_path_persistence_and_immediate_cleanup() -> None:
    tmp_dir = Path(tempfile.mkdtemp(prefix="flame_测试_café_"))
    db = tmp_dir / "कॅश_data.db"
    try:
        sc = SQLiteSearchCache(db, enabled=True, ttl_seconds=60)
        sc.set("unicode-key", {"note": "héllo 日本語"})

        pc = SQLitePageCache(db, enabled=True, ttl_seconds=60)
        pc.set_page("https://example.org/u", {"body": "über".encode("utf-8"), "status_code": 200})

        vt = PageVersionTracker(db, enabled=True)
        vt.record_observation("https://example.org/u", "Snapshot α = 1")

        # Verify WAL mode is active via a separate read connection closed explicitly.
        with closing(sqlite3.connect(str(db), timeout=5.0)) as conn:
            mode = conn.execute("PRAGMA journal_mode;").fetchone()[0]
            assert str(mode).lower() == "wal"

        # Reopen fresh instances to verify persistence across restarts.
        assert SQLiteSearchCache(db).get("unicode-key") == {"note": "héllo 日本語"}
        assert SQLitePageCache(db).get_page("https://example.org/u")["body"] == "über".encode("utf-8")
        latest = PageVersionTracker(db).get_latest("https://example.org/u")
        assert latest is not None and latest.content == "Snapshot α = 1"
    finally:
        # Must succeed immediately without sleeps, retries, or forced gc (WinError 32 guard).
        shutil.rmtree(tmp_dir)
    assert not tmp_dir.exists()


def test_sqlite_multithreaded_concurrent_access_and_cleanup(tmp_path: Path) -> None:
    db = tmp_path / "concurrent.db"
    sc = SQLiteSearchCache(db, enabled=True, ttl_seconds=60)
    pc = SQLitePageCache(db, enabled=True, ttl_seconds=60)
    vt = PageVersionTracker(db, enabled=True)
    errors: list[Exception] = []

    def _worker(idx: int) -> None:
        try:
            for j in range(5):
                key = f"t{idx}-j{j}"
                sc.set(key, {"idx": idx, "j": j})
                assert sc.get(key) == {"idx": idx, "j": j}
                url = f"https://example.org/t{idx}/p{j}"
                pc.set_page(url, {"body": f"body-{idx}-{j}".encode("utf-8"), "status_code": 200})
                assert pc.get_page(url) is not None
                vt.record_observation(url, f"Content {idx} {j}")
        except Exception as exc:  # pragma: no cover - captured for assertion
            errors.append(exc)

    threads = [threading.Thread(target=_worker, args=(i,)) for i in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert errors == []
    # Immediate delete inside a dedicated subdirectory also proves no lingering thread handles.
    sub = tmp_path / "sub_cleanup"
    sub_db = sub / "t.db"
    SQLiteSearchCache(sub_db).set("x", {"ok": True})
    shutil.rmtree(sub)
    assert not sub.exists()


# ---------------------------------------------------------------------------
# Phase 9.2: Shared path-keyed WAL initialization synchronization regressions
# ---------------------------------------------------------------------------

def test_concurrent_first_init_with_barrier_and_wal_runs_once(tmp_path: Path) -> None:
    """Test A: 8 barrier-synchronized threads hit a brand-new DB simultaneously."""
    from app.utils.sqlite_lock import active_lock_count

    db = tmp_path / "barrier_init.db"
    sc = SQLiteSearchCache(db, enabled=True, ttl_seconds=60)
    workers = 8
    barrier = threading.Barrier(workers)
    errors: list[Exception] = []

    def _run(idx: int) -> None:
        try:
            barrier.wait(timeout=5.0)
            sc.set(f"b-{idx}", {"worker": idx})
            assert sc.get(f"b-{idx}") == {"worker": idx}
        except Exception as exc:  # pragma: no cover - captured for assertion
            errors.append(exc)

    threads = [threading.Thread(target=_run, args=(i,)) for i in range(workers)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert errors == []
    for i in range(workers):
        assert sc.get(f"b-{i}") == {"worker": i}, f"missing write for worker {i}"
    assert active_lock_count() == 0

    with closing(sqlite3.connect(str(db), timeout=5.0)) as conn:
        assert str(conn.execute("PRAGMA journal_mode;").fetchone()[0]).lower() == "wal"

    shutil.rmtree(tmp_path / "missing", ignore_errors=True)


def test_multiple_store_instances_sharing_one_db_path(tmp_path: Path) -> None:
    """Test B: Distinct instances of same & different store classes share one lock."""
    from app.utils.sqlite_lock import active_lock_count

    db = tmp_path / "shared_instances.db"
    # Mix relative/resolved forms to verify path normalization maps to the same lock.
    sc_a = SQLiteSearchCache(db, enabled=True, ttl_seconds=60)
    sc_b = SQLiteSearchCache(db.parent / "." / db.name, enabled=True, ttl_seconds=60)
    pc = SQLitePageCache(db, enabled=True, ttl_seconds=60)
    vt = PageVersionTracker(db, enabled=True)

    barrier = threading.Barrier(8)
    errors: list[Exception] = []

    def _run(idx: int) -> None:
        try:
            barrier.wait(timeout=5.0)
            if idx % 4 == 0:
                sc_a.set(f"a-{idx}", {"src": "a", "idx": idx})
                assert sc_a.get(f"a-{idx}") == {"src": "a", "idx": idx}
            elif idx % 4 == 1:
                sc_b.set(f"b-{idx}", {"src": "b", "idx": idx})
                assert sc_b.get(f"b-{idx}") == {"src": "b", "idx": idx}
            elif idx % 4 == 2:
                pc.set_page(f"https://example.org/{idx}", {"body": f"p-{idx}".encode("utf-8"), "status_code": 200})
                assert pc.get_page(f"https://example.org/{idx}") is not None
            else:
                res = vt.record_observation(f"https://example.org/v/{idx}", f"Version {idx}")
                assert res.change_kind == "initial"
                assert vt.get_latest(f"https://example.org/v/{idx}") is not None
        except Exception as exc:  # pragma: no cover - captured for assertion
            errors.append(exc)

    threads = [threading.Thread(target=_run, args=(i,)) for i in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert errors == []
    assert sc_b.get("a-0") == {"src": "a", "idx": 0}
    assert sc_a.get("b-1") == {"src": "b", "idx": 1}
    assert sc_b.get("a-4") == {"src": "a", "idx": 4}
    assert sc_a.get("b-5") == {"src": "b", "idx": 5}
    assert pc.get_page("https://example.org/2")["body"] == b"p-2"
    assert vt.get_latest("https://example.org/v/3").content == "Version 3"
    assert active_lock_count() == 0


def test_repeated_concurrent_init_stress_10_iterations() -> None:
    """Test C: Repeat barrier-synchronized brand-new DB init 10 times + immediate cleanup."""
    from app.utils.sqlite_lock import active_lock_count

    for iteration in range(10):
        tmp_dir = Path(tempfile.mkdtemp(prefix=f"flame_stress_{iteration}_"))
        try:
            db = tmp_dir / "stress.db"
            sc1 = SQLiteSearchCache(db, enabled=True, ttl_seconds=60)
            sc2 = SQLiteSearchCache(db, enabled=True, ttl_seconds=60)
            pc = SQLitePageCache(db, enabled=True, ttl_seconds=60)
            vt = PageVersionTracker(db, enabled=True)
            barrier = threading.Barrier(8)
            errors: list[Exception] = []

            def _worker(idx: int) -> None:
                try:
                    barrier.wait(timeout=5.0)
                    target = sc1 if idx % 2 == 0 else sc2
                    target.set(f"k-{idx}", {"iter": iteration, "idx": idx})
                    assert target.get(f"k-{idx}") == {"iter": iteration, "idx": idx}
                    if idx < 4:
                        pc.set_page(f"https://example.org/{iteration}/{idx}", {"body": b"ok", "status_code": 200})
                    else:
                        vt.record_observation(f"https://example.org/{iteration}/{idx}", f"iter {iteration} idx {idx}")
                except Exception as exc:  # pragma: no cover - captured for assertion
                    errors.append(exc)

            threads = [threading.Thread(target=_worker, args=(i,)) for i in range(8)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()

            assert errors == [], f"iteration {iteration} errors: {errors}"
            for i in range(8):
                assert sc1.get(f"k-{i}") == {"iter": iteration, "idx": i}, f"iter {iteration} missing k-{i}"
            assert active_lock_count() == 0
        finally:
            shutil.rmtree(tmp_dir)
        assert not tmp_dir.exists()


def test_init_exception_closes_conn_keeps_uninitialized_and_recovers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Test D: Failed init closes conn, keeps _initialized=False, and later retry succeeds."""
    from app.utils.sqlite_lock import active_lock_count

    real_connect = sqlite3.connect
    tracked: list[_TrackingConnection] = []
    fail_once = {"flag": True}

    class _FailFirstCreateConn(_TrackingConnection):
        def execute(self, sql, *args, **kwargs):  # type: ignore[no-untyped-def]
            if fail_once["flag"] and "CREATE TABLE" in str(sql).upper():
                fail_once["flag"] = False
                raise sqlite3.OperationalError("simulated first init failure")
            return super().execute(sql, *args, **kwargs)

    def _spy(*args, **kwargs):  # type: ignore[no-untyped-def]
        proxy = _FailFirstCreateConn(real_connect(*args, **kwargs))
        tracked.append(proxy)
        return proxy

    monkeypatch.setattr(sqlite3, "connect", _spy)

    db_dir = tmp_path / "recover_dir"
    db = db_dir / "recover.db"
    sc = SQLiteSearchCache(db, enabled=True, ttl_seconds=60)

    # Direct _connect() must propagate initialization failure without swallowing it.
    with pytest.raises(sqlite3.OperationalError, match="simulated first init failure"):
        sc._connect()

    assert tracked and tracked[0].closed is True
    assert sc._initialized is False
    assert active_lock_count() == 0

    # Subsequent valid initialization must succeed and persist data.
    sc.set("after-recover", {"ok": True})
    assert sc._initialized is True
    assert sc.get("after-recover") == {"ok": True}
    assert all(c.closed for c in tracked)

    # Verify WAL pragma is NOT re-executed on subsequent connections once initialized.
    wal_calls: list[str] = []

    class _WalSpyConn(_TrackingConnection):
        def execute(self, sql, *args, **kwargs):  # type: ignore[no-untyped-def]
            if "JOURNAL_MODE" in str(sql).upper():
                wal_calls.append(str(sql))
            return super().execute(sql, *args, **kwargs)

    monkeypatch.setattr(sqlite3, "connect", lambda *a, **kw: _WalSpyConn(real_connect(*a, **kw)))
    assert sc.get("after-recover") == {"ok": True}
    assert wal_calls == []

    shutil.rmtree(db_dir)
    assert not db_dir.exists()
