"""Backup: sqlite copies, secret skipping, modes, rotation, restore test, status; smoke test; disk watch."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from fakes import DtClock as Clock

from personal_claude_assistant.backup.feature import BackupFeature
from personal_claude_assistant.backup.service import BackupService
from personal_claude_assistant.backup.watch import DiskWatch, db_check, smoke
from personal_claude_assistant.config import BackupConfig


def make_db(p: Path, rows: int = 3) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(p)
    con.execute("CREATE TABLE t (x)")
    con.executemany("INSERT INTO t VALUES (?)", [(i,) for i in range(rows)])
    con.commit()
    con.close()


@pytest.fixture
def env(tmp_path):
    data = tmp_path / "data"
    make_db(data / "state.db")
    make_db(data / "sub" / "kitchen.db", 5)
    (data / "state.json").write_text("{}")
    (data / "dashboard_token").write_text("x")
    (data / "api_token.json").write_text("{}")
    (data / ".env").write_text("A=1")
    clock = Clock(datetime(2026, 3, 10, 3, 0).astimezone())
    svc = BackupService(
        BackupConfig(), [("data", data)], tmp_path / "bk", data / "backup_state.json", data, clock=clock
    )
    return svc, clock, data


def test_backup_copies_dbs_and_skips_secrets(env):
    svc, _c, _d = env
    day = svc.backup()
    assert (
        sqlite3.connect(day / "data" / "sub" / "kitchen.db").execute("SELECT COUNT(*) FROM t").fetchone()[0]
        == 5
    )
    assert (day / "data" / "state.json").exists()
    names = {p.name for p in day.rglob("*") if p.is_file()}
    assert not names & {"dashboard_token", "api_token.json", ".env"}
    assert day.stat().st_mode & 0o777 == 0o700 and (day / "data").stat().st_mode & 0o777 == 0o700
    assert (day / "data" / "state.db").stat().st_mode & 0o777 == 0o600


def test_backup_dir_inside_data_is_not_recursed(env):
    svc, _c, data = env
    svc.dest = data / "bk"
    svc.backup()
    svc.backup()
    assert not list((data / "bk").rglob("bk"))


def test_a_failed_run_neither_replaces_nor_counts_as_a_backup(env, monkeypatch):
    svc, clock, _d = env
    svc.cfg = BackupConfig(keep_daily=2, keep_weekly=1)
    assert svc.run_sync().startswith("backup ok")
    good = svc.dest / "2026-03-10" / "data" / "sub" / "kitchen.db"
    copy = BackupService._copy_config

    def full_disk(self, day, report):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(BackupService, "_copy_config", full_disk)
    assert "FAILED" in svc.run_sync() and good.exists()  # `/backup now` on the same day
    for _ in range(3):
        clock.now += timedelta(days=1)
        assert "FAILED" in svc.run_sync()
    assert [p.name for p in svc.dest.iterdir()] == ["2026-03-10"]
    monkeypatch.setattr(BackupService, "_copy_config", copy)
    clock.now += timedelta(days=1)
    assert svc.run_sync().startswith("backup ok") and good.exists()


def test_rotation_keeps_daily_and_weekly(env):
    svc, clock, _d = env
    start = datetime(2026, 1, 1, 3, 0).astimezone()
    for i in range(60):
        (svc.dest / (start + timedelta(days=i)).date().isoformat()).mkdir(parents=True)
    svc.rotate()
    kept = [d.isoformat() for d in svc._days()]
    assert len(kept) <= 7 + 4 and kept[0] == "2026-03-01" and "2026-02-23" in kept
    assert "2026-01-05" not in kept


def test_run_restore_status_and_morning(env):
    svc, clock, data = env
    assert "backup ok" in svc.run_sync()
    assert svc.state["restore"]["ok"] and "2 db(s)" in svc.state["restore"]["detail"]
    assert svc.healthy()[0] and svc.morning_info() is None
    assert "last success" in svc.status() and "not set up" in svc.status()
    # failure: broken source db
    (data / "bad.db").write_bytes(b"not a database" * 100)
    assert "FAILED" in svc.run_sync()
    assert svc.morning_info().startswith("Backup problem") and not svc.healthy()[0]
    (data / "bad.db").unlink()
    assert "backup ok" in svc.run_sync()
    assert svc.morning_info() == "Backup: working again" and svc.morning_info() is None


def test_restore_test_detects_corruption(env):
    svc, _c, _d = env
    day = svc.backup()
    (day / "data" / "state.db").write_bytes(b"garbage" * 200)
    r = svc.restore_test(day)
    assert not r["ok"] and "state.db" in r["detail"]


def test_stale_is_unhealthy(env):
    svc, clock, _d = env
    svc.run_sync()
    clock.now += timedelta(hours=40)
    assert not svc.healthy()[0]


async def test_smoke_posts_only_on_failure(tmp_path):
    said: list[tuple[str, str]] = []

    async def say(t, k):
        said.append((t, k))

    make_db(tmp_path / "state.db")

    async def ok():
        return None

    async def bad():
        return "HTTP 500"

    async def boom():
        raise RuntimeError

    assert await smoke({"db": db_check(tmp_path / "state.db"), "x": ok}, say) == [] and not said
    res = await smoke({"healthz": bad, "agent": boom}, say)
    assert len(res) == 2 and said == [("Start check: healthz: HTTP 500; agent: RuntimeError", "report")]


async def test_disk_watch_threshold_and_cooldown(tmp_path):
    said: list[tuple[str, str]] = []
    t = [1000.0]
    free = [10 * 1024**3]

    async def say(text, kind):
        said.append((text, kind))

    w = DiskWatch(tmp_path, 5, say, usage=lambda p: free[0], clock=lambda: t[0])
    assert not await w.check()
    free[0] = 2 * 1024**3
    assert await w.check() and not await w.check()
    t[0] += 13 * 3600
    assert await w.check()
    assert len(said) == 2 and said[0][1] == "safety" and "2.0 GB" in said[0][0]


async def test_command_status_and_now(env):
    svc, _c, _d = env
    f = BackupFeature()
    f.svc = svc
    assert "no successful run" in await f.command(None, "")
    assert "backup ok" in await f.command(None, "now")
    assert "backup" in f.commands()


def test_rotation_never_touches_non_date_folders_or_files(env):
    svc, _c, _d = env
    start = datetime(2026, 1, 1, 3, 0).astimezone()
    for i in range(40):
        (svc.dest / (start + timedelta(days=i)).date().isoformat()).mkdir(parents=True)
    (svc.dest / "photos").mkdir()
    (svc.dest / "photos" / "keep.txt").write_text("mine")
    (svc.dest / "2026-13-45").mkdir()  # looks like a date, is not one
    (svc.dest / "notes.txt").write_text("mine")
    gone = svc.rotate()
    assert gone and all(g[:2] == "20" and g[4] == "-" for g in gone)
    assert (svc.dest / "photos" / "keep.txt").read_text() == "mine"
    assert (svc.dest / "2026-13-45").is_dir() and (svc.dest / "notes.txt").read_text() == "mine"


def test_failed_restore_test_is_flagged_in_status(env, monkeypatch):
    svc, _c, _d = env
    monkeypatch.setattr(
        svc,
        "restore_test",
        lambda folder=None: {"at": svc.clock().isoformat(), "ok": False, "detail": "x.db: bad"},
    )
    assert "backup ok" in svc.run_sync()
    assert svc.state["failing"] and svc.state["error"] == "restore test: x.db: bad"
    status = svc.status()
    assert "Problem: restore test: x.db: bad" in status and "FAILED" in status
    assert not svc.healthy()[0]


def test_restore_test_without_any_backup_and_corrupt_state(env):
    svc, _c, _d = env
    r = svc.restore_test()
    assert not r["ok"] and "no backup to test" in r["detail"]
    svc.state_path.write_text("{not json")
    assert svc._load() == {}
    svc.state_path.write_text("[1]")
    assert svc._load() == {}


async def test_nightly_loop_survives_a_failing_run(env):
    import asyncio

    svc, _c, _d = env
    stop = asyncio.Event()
    calls = []

    def boom():
        calls.append(1)
        if len(calls) >= 2:
            stop.set()
        raise RuntimeError("disk gone")

    svc.run_sync = boom
    svc.seconds_until = lambda: 0.0
    feat = BackupFeature()
    feat.svc = svc
    await asyncio.wait_for(feat._nightly(stop), 5)
    assert len(calls) == 2


def test_sqlite_copy_reads_a_database_below_a_folder_with_a_hash_sign(tmp_path: Path):
    from personal_claude_assistant.backup.service import _sqlite_copy

    src = tmp_path / "home #2" / "state.db"
    src.parent.mkdir()
    con = sqlite3.connect(src)
    con.execute("CREATE TABLE t (x)")
    con.execute("INSERT INTO t VALUES (7)")
    con.commit()
    con.close()

    _sqlite_copy(src, tmp_path / "copy.db")

    out = sqlite3.connect(tmp_path / "copy.db")
    assert out.execute("SELECT x FROM t").fetchone() == (7,)
    out.close()
