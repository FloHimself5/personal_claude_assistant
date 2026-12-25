"""Nightly jobs after an outage: what is made up for, once, and what is not. Fake clocks only."""

from __future__ import annotations

import asyncio
import os
import sqlite3
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
from fakes import DtClock

from personal_claude_assistant.backup import feature as backup_feature
from personal_claude_assistant.backup.feature import BackupFeature
from personal_claude_assistant.backup.service import BackupService
from personal_claude_assistant.config import BackupConfig, RoutinesConfig, SecurityCheckConfig
from personal_claude_assistant.debugger.nightly import FileLock, lock_path
from personal_claude_assistant.routines.service import RoutineService
from personal_claude_assistant.routines.store import RoutineStore
from personal_claude_assistant.security.feature import SecurityCheck
from personal_claude_assistant.security.scan import Scanner
from personal_claude_assistant.util.clock import missed


def day(d: int, h: int, m: int = 0) -> datetime:
    return datetime(2026, 3, d, h, m).astimezone()


def test_missed():
    assert missed("03:00", day(10, 16), None)
    assert missed("03:00", day(10, 16), day(9, 3))
    assert not missed("03:00", day(10, 16), day(10, 3))
    assert not missed("03:00", day(10, 2, 59), day(9, 3))
    assert missed("03:00", day(10, 3), day(9, 3))


# ---- backup ----


@pytest.fixture
def backup(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    con = sqlite3.connect(data / "state.db")
    con.execute("CREATE TABLE t (x)")
    con.commit()
    con.close()
    clock = DtClock(day(9, 3))

    def make() -> tuple[BackupFeature, list[datetime]]:
        """The instance after a (re)start, and the times of its backup runs."""
        svc = BackupService(
            BackupConfig(), [("data", data)], tmp_path / "bk", data / "backup_state.json", data, clock=clock
        )
        runs: list[datetime] = []
        real = svc._run
        svc._run = lambda force: runs.append(clock.now) or real(force)
        f = BackupFeature()
        f.svc, f.ctx = svc, SimpleNamespace(data_dir=data)
        return f, runs

    make()[0].svc.run_sync()  # the last good night
    return make, clock, data


async def test_a_missed_backup_runs_once_after_the_start(backup, tmp_path):
    make, clock, _ = backup
    clock.now = day(10, 16, 20)
    f, runs = make()
    await f._catch_up(asyncio.Event(), delay=0)
    await f._catch_up(asyncio.Event(), delay=0)
    assert len(runs) == 1 and (tmp_path / "bk" / "2026-03-10").is_dir()
    f, runs = make()  # the next restart
    await f._catch_up(asyncio.Event(), delay=0)
    assert runs == []
    clock.now = day(11, 3)
    assert f.svc.run_if_missed().startswith("backup ok")  # the next night is a normal one


async def test_no_catch_up_after_an_ordinary_restart_or_right_before_the_regular_run(backup):
    make, clock, _ = backup
    clock.now = day(9, 16)
    f, runs = make()
    await f._catch_up(asyncio.Event(), delay=0)
    clock.now = day(11, 2, 45)  # two nights missed, but the next run is 15 minutes away
    await f._catch_up(asyncio.Event(), delay=0)
    assert runs == []


async def test_a_failed_backup_is_not_repeated_at_every_restart(backup, monkeypatch):
    make, clock, _ = backup
    clock.now = day(10, 16)
    f, runs = make()
    monkeypatch.setattr(f.svc, "backup", lambda: (_ for _ in ()).throw(OSError("disk full")))
    await f._catch_up(asyncio.Event(), delay=0)
    assert len(runs) == 1 and f.svc.problem() is not None
    f, runs = make()
    await f._catch_up(asyncio.Event(), delay=0)
    assert runs == []


async def test_the_catch_up_does_not_hold_up_the_start(backup):
    make, clock, _ = backup
    clock.now = day(10, 16)
    f, runs = make()
    stop = asyncio.Event()
    task = asyncio.create_task(f._catch_up(stop))
    await asyncio.sleep(0.02)
    assert runs == [] and not task.done()  # it waits, the rest of the server starts
    stop.set()
    await asyncio.wait_for(task, 2)
    assert runs == []
    assert f._catch_up in f.background()


async def test_two_instances_take_turns(backup, monkeypatch):
    make, clock, data = backup
    clock.now = day(10, 16)
    monkeypatch.setattr(backup_feature, "LOCK_RETRY", 0.01)
    monkeypatch.setattr(backup_feature, "LOCK_TRIES", 1000)
    other = FileLock(lock_path(data).with_name("backup-catch-up.lock"))
    assert other.acquire()
    f, runs = make()
    task = asyncio.create_task(f._catch_up(asyncio.Event(), delay=0))
    await asyncio.sleep(0.1)
    assert runs == []
    other.release()
    await asyncio.wait_for(task, 5)
    assert len(runs) == 1


# ---- security check ----


async def test_a_missed_scan_is_made_up_for_and_covers_the_time_since_the_last(tmp_path):
    ws = tmp_path / "ws"
    ws.mkdir()
    clock, posts, sinces = DtClock(day(9, 4, 30)), [], []

    async def post(text, actions, card):
        posts.append(text)

    def scanner():
        s = Scanner([ws], data_dir=tmp_path, executable_roots=[ws], now=clock.now.timestamp())
        real = s.run
        s.run = lambda: sinces.append(s.since) or real()
        return s

    def make():
        return SecurityCheck(SecurityCheckConfig(), scanner, tmp_path / "s.json", post, clock)

    assert await make().run_once() == "clean"
    f = ws / "n.txt"  # written on the 9th at 12:00, more than 24 h before the scan that is made up for
    f.write_text("token = ghp_" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4")
    os.utime(f, (day(9, 12).timestamp(),) * 2)
    clock.now = day(10, 16)
    svc, stop = make(), asyncio.Event()
    task = asyncio.create_task(svc.run(stop, catch_up_delay=0))
    while len(sinces) < 2:
        await asyncio.sleep(0.01)
    await asyncio.sleep(0.05)
    stop.set()
    await asyncio.wait_for(task, 2)
    assert len(sinces) == 2 and sinces[1] == day(9, 4, 30).timestamp()
    assert len(posts) == 1


# ---- routines: memory upkeep yes, messages no ----


class NoChannel:
    def __init__(self) -> None:
        self.sent = []


async def test_memory_upkeep_is_made_up_for_but_no_message(tmp_path):
    cfg = RoutinesConfig()
    clock = DtClock(datetime(2026, 3, 10, 16, 0))
    store = RoutineStore(tmp_path / "state.db")
    ctx = SimpleNamespace(workspace=tmp_path, tz=None)

    def make():
        svc = RoutineService(cfg, store, NoChannel(), "MAIN", ctx, None, now_fn=clock)
        ran: list[str] = []
        svc._spawn = lambda name, coro: (coro.close(), ran.append(name))
        svc.tick_brief = lambda now: None
        return svc, ran

    svc, ran = make()
    svc.tick(clock.now)
    clock.now += timedelta(minutes=11)
    svc.tick(clock.now)
    assert ran == []  # a new instance has missed nothing
    for b in svc.builtins():
        store.set_last_slot(f"builtin:{b.key}", datetime(2026, 3, 8, 3, 30))
    svc, ran = make()
    svc.tick(clock.now)
    assert ran == []  # not at the same moment as the missed backup
    clock.now += timedelta(minutes=11)
    svc.tick(clock.now)
    svc.tick(clock.now)
    assert ran == ["memory_upkeep"]  # once, and neither the briefing nor the weekly review
