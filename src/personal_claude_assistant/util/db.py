"""Thread-safe SQLite connection shared by a store across threads.

``sqlite3.connect(..., check_same_thread=False)`` only disables Python's thread check; using one
connection from several threads at once (e.g. FastAPI's threadpool running sync dependencies)
can corrupt its state ("file is not a database"). :class:`LockedConnection` serialises every
call under an ``RLock`` and fetches result rows eagerly, so no cursor is used outside the lock.
Use ``with conn.lock:`` around multi-statement sequences that must not interleave.
"""

from __future__ import annotations

import sqlite3
import threading
from collections.abc import Iterable, Iterator, Sequence
from pathlib import Path
from typing import Any
from urllib.parse import quote


def file_uri(posix_path: str) -> str:
    """``file:`` URI of an absolute path written with forward slashes, percent-encoded (drive colon kept)."""
    return "file:" + quote(posix_path, safe="/:")


def read_only_uri(path: str | Path) -> str:
    """``file:`` URI that opens `path` read-only with ``sqlite3.connect(..., uri=True)``. A raw path in
    the URI would end at the first ``?`` or ``#`` of a folder name, and ``%41`` would be read as ``A``."""
    return file_uri(Path(path).absolute().as_posix()) + "?mode=ro"


def snapshot_uri(path: str | Path) -> str:
    """Read-only URI for a finished copy that nobody writes to (a backup). ``immutable`` keeps SQLite from
    creating ``-wal``/``-shm`` files next to it, which a copy still marked as WAL would need: some SQLite
    builds, and any read-only folder, refuse that with an OperationalError."""
    return read_only_uri(path) + "&immutable=1"


class Result:
    """A cursor-like, fully materialised query result."""

    def __init__(self, cur: sqlite3.Cursor) -> None:
        self.description = cur.description
        self.rows: list[Any] = cur.fetchall() if cur.description is not None else []
        self.rowcount = cur.rowcount
        self.lastrowid = cur.lastrowid
        self._pos = 0

    def fetchone(self) -> Any:
        if self._pos >= len(self.rows):
            return None
        row = self.rows[self._pos]
        self._pos += 1
        return row

    def fetchmany(self, size: int = 1) -> list[Any]:
        out = self.rows[self._pos : self._pos + size]
        self._pos += len(out)
        return out

    def fetchall(self) -> list[Any]:
        out = self.rows[self._pos :]
        self._pos = len(self.rows)
        return out

    def __iter__(self) -> Iterator[Any]:
        while (row := self.fetchone()) is not None:
            yield row


class LockedConnection:
    """A :class:`sqlite3.Connection` whose every operation runs under one re-entrant lock."""

    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn
        self.lock = threading.RLock()

    @property
    def raw(self) -> sqlite3.Connection:
        """The underlying connection; only touch it while holding :attr:`lock`."""
        return self._conn

    @property
    def row_factory(self) -> Any:
        return self._conn.row_factory

    @row_factory.setter
    def row_factory(self, value: Any) -> None:
        with self.lock:
            self._conn.row_factory = value

    @property
    def in_transaction(self) -> bool:
        return self._conn.in_transaction

    @property
    def total_changes(self) -> int:
        return self._conn.total_changes

    def execute(self, sql: str, params: Sequence[Any] | dict[str, Any] = ()) -> Result:
        with self.lock:
            return Result(self._conn.execute(sql, params))

    def executemany(self, sql: str, seq: Iterable[Any]) -> Result:
        with self.lock:
            return Result(self._conn.executemany(sql, seq))

    def executescript(self, script: str) -> Result:
        with self.lock:
            return Result(self._conn.executescript(script))

    def commit(self) -> None:
        with self.lock:
            self._conn.commit()

    def rollback(self) -> None:
        with self.lock:
            self._conn.rollback()

    def close(self) -> None:
        with self.lock:
            self._conn.close()

    def __enter__(self) -> LockedConnection:
        self.lock.acquire()
        try:
            self._conn.__enter__()
        except BaseException:
            self.lock.release()
            raise
        return self

    def __exit__(self, *exc: Any) -> bool:
        try:
            return bool(self._conn.__exit__(*exc))
        finally:
            self.lock.release()


def connect(path: str | Path, **kw: Any) -> LockedConnection:
    """Open ``path`` like ``sqlite3.connect`` (cross-thread allowed) behind a lock."""
    kw.setdefault("check_same_thread", False)
    return LockedConnection(sqlite3.connect(path, **kw))
