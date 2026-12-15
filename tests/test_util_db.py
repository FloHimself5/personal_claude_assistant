"""LockedConnection: one SQLite connection shared safely across threads."""

import sqlite3
import threading
import time
from pathlib import Path, PureWindowsPath

import pytest

from personal_claude_assistant.app_api.devices import DeviceStore
from personal_claude_assistant.util.db import LockedConnection, connect, file_uri, read_only_uri


def _hammer(n_threads: int, fn) -> list[BaseException]:
    errors: list[BaseException] = []
    start = threading.Barrier(n_threads)

    def run(i: int) -> None:
        start.wait()
        try:
            fn(i)
        except BaseException as e:  # noqa: BLE001 - collected for the assertion
            errors.append(e)

    threads = [threading.Thread(target=run, args=(i,)) for i in range(n_threads)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return errors


def test_result_is_cursor_like(tmp_path: Path) -> None:
    db = connect(tmp_path / "t.db")
    assert isinstance(db, LockedConnection)
    db.executescript("CREATE TABLE t (id INTEGER PRIMARY KEY, v TEXT);")
    cur = db.execute("INSERT INTO t (v) VALUES (?)", ("a",))
    assert cur.lastrowid == 1 and cur.rowcount == 1
    db.executemany("INSERT INTO t (v) VALUES (?)", [("b",), ("c",)])
    db.commit()
    res = db.execute("SELECT id, v FROM t ORDER BY id")
    assert [d[0] for d in res.description] == ["id", "v"]
    assert res.fetchone() == (1, "a")
    assert list(res) == [(2, "b"), (3, "c")]
    assert res.fetchone() is None
    db.row_factory = sqlite3.Row
    row = db.execute("SELECT v FROM t WHERE id = 2").fetchone()
    assert row["v"] == "b"
    try:
        with db:
            db.execute("INSERT INTO t (v) VALUES ('x')")
            raise RuntimeError
    except RuntimeError:
        pass
    assert db.execute("SELECT COUNT(*) FROM t").fetchone()[0] == 3
    db.close()


def test_concurrent_reads_and_writes(tmp_path: Path) -> None:
    db = connect(tmp_path / "c.db")
    db.execute("PRAGMA journal_mode=WAL")
    db.executescript("CREATE TABLE t (id INTEGER PRIMARY KEY, thread INTEGER, n INTEGER);")

    def work(i: int) -> None:
        for n in range(200):
            db.execute("INSERT INTO t (thread, n) VALUES (?, ?)", (i, n))
            db.commit()
            rows = db.execute("SELECT thread, n FROM t WHERE thread = ?", (i,)).fetchall()
            assert len(rows) == n + 1
            for _ in db.execute("SELECT * FROM t LIMIT 50"):
                pass

    assert _hammer(8, work) == []
    assert db.execute("SELECT COUNT(*) FROM t").fetchone()[0] == 8 * 200


def test_device_authenticate_concurrently(tmp_path: Path) -> None:
    store = DeviceStore(tmp_path / "app.db", clock=time.time)
    code, _ = store.new_code("u1")
    paired = store.redeem(code, "Phone")
    assert paired is not None
    token, device = paired

    def work(i: int) -> None:
        for n in range(200):
            if n % 50 == 0:  # force the last_seen write path too
                store._db.execute("UPDATE app_devices SET last_seen = NULL")
            found = store.authenticate(token)
            assert found is not None and found.id == device.id
            assert store.authenticate("wrong") is None

    assert _hammer(8, work) == []


@pytest.mark.parametrize("folder", ["plain", "second #2", "what?", "100%41", "with space", "ümlaut"])
def test_read_only_uri_opens_a_database_in_an_oddly_named_folder(tmp_path: Path, folder: str):
    db = tmp_path / folder / "state.db"
    db.parent.mkdir()
    with sqlite3.connect(db) as con:
        con.execute("CREATE TABLE t (x)")
        con.execute("INSERT INTO t VALUES (7)")
    con.close()

    ro = sqlite3.connect(read_only_uri(db), uri=True)
    try:
        assert ro.execute("SELECT x FROM t").fetchone() == (7,)
        with pytest.raises(sqlite3.OperationalError):
            ro.execute("INSERT INTO t VALUES (8)")
    finally:
        ro.close()
    assert sorted(p.name for p in tmp_path.iterdir()) == [folder]  # nothing created beside it


def test_file_uri_writes_a_windows_path_with_forward_slashes():
    posix = PureWindowsPath(r"C:\Users\someone\My Data #1\state.db").as_posix()
    assert file_uri(posix) == "file:C:/Users/someone/My%20Data%20%231/state.db"
