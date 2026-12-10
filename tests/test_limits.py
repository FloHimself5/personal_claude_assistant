"""Shared-limit protection: cross-process run slots and the per-instance daily budget."""

import asyncio
import subprocess
import sys
import threading
from datetime import datetime, timedelta

import pytest

from personal_claude_assistant.core.limits import (
    DEFAULT_MAX_CONCURRENT,
    DailyBudget,
    RunSlots,
    read_max_concurrent,
    run_slot,
)
from personal_claude_assistant.usage.events import UsageStore


def test_max_concurrent_from_shared_file(tmp_path):
    assert read_max_concurrent(tmp_path) == DEFAULT_MAX_CONCURRENT
    (tmp_path / "limits.yaml").write_text("limits:\n  max_concurrent_turns: 3\n")
    assert read_max_concurrent(tmp_path) == 3
    assert RunSlots(tmp_path).limit() == 3  # re-read: one number for every instance
    (tmp_path / "limits.yaml").write_text("limits:\n  max_concurrent_turns: 0\n")
    assert read_max_concurrent(tmp_path) == 1
    (tmp_path / "limits.yaml").write_text("limits: [oops\n")
    assert read_max_concurrent(tmp_path) == DEFAULT_MAX_CONCURRENT


def test_two_lock_objects_across_threads_share_the_slots(tmp_path):
    a, b = RunSlots(tmp_path, max_concurrent=1), RunSlots(tmp_path, max_concurrent=1)
    held = a.try_acquire()
    assert held is not None
    got: list[object] = []
    t = threading.Thread(target=lambda: got.append(b.try_acquire()))
    t.start()
    t.join()
    assert got == [None]
    held.release()
    held.release()  # idempotent
    again = b.try_acquire()
    assert again is not None
    again.release()


def test_slot_held_by_another_process_blocks(tmp_path):
    slots = RunSlots(tmp_path, max_concurrent=1)
    slots.lock_dir.mkdir(parents=True)
    code = (
        "import fcntl, os, sys\n"
        "fd = os.open(sys.argv[1], os.O_RDWR | os.O_CREAT)\n"
        "fcntl.flock(fd, fcntl.LOCK_EX)\n"
        "print('held', flush=True)\n"
        "sys.stdin.readline()\n"
    )
    proc = subprocess.Popen(
        [sys.executable, "-c", code, str(slots.lock_dir / "slot-0.lock")],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        assert proc.stdout.readline().strip() == "held"
        assert slots.try_acquire() is None
        assert RunSlots(tmp_path, max_concurrent=2).try_acquire() is not None  # slot-1 is free
    finally:
        proc.communicate("\n", timeout=10)
    slot = slots.try_acquire()
    assert slot is not None
    slot.release()


async def test_slot_released_on_exception(tmp_path):
    slots = RunSlots(tmp_path, max_concurrent=1)
    with pytest.raises(RuntimeError):
        async with run_slot(slots, label="t"):
            assert slots.try_acquire() is None
            raise RuntimeError("boom")
    slot = slots.try_acquire()
    assert slot is not None
    slot.release()


async def test_waiter_gets_notice_then_slot(tmp_path):
    slots = RunSlots(tmp_path, max_concurrent=1, poll=0.01, wait_notice=0.05)
    notices: list[str] = []

    async def on_wait():
        notices.append("waiting")

    first = slots.try_acquire()
    assert first is not None
    waiter = asyncio.create_task(slots.acquire(on_wait, "second"))
    await asyncio.sleep(0.15)
    assert not waiter.done() and notices == ["waiting"]
    first.release()
    second = await asyncio.wait_for(waiter, 2)
    assert notices == ["waiting"]  # once
    second.release()


async def test_hold_pause_lets_others_run(tmp_path):
    slots = RunSlots(tmp_path, max_concurrent=1, poll=0.01)
    async with slots.hold(label="job") as h:
        h.pause()
        other = slots.try_acquire()
        assert other is not None
        resumed = asyncio.create_task(h.resume())
        await asyncio.sleep(0.05)
        assert not resumed.done()
        other.release()
        await asyncio.wait_for(resumed, 2)
        assert slots.try_acquire() is None
    slot = slots.try_acquire()
    assert slot is not None
    slot.release()


async def test_no_op_outside_instance_mode(tmp_path, monkeypatch):
    monkeypatch.delenv("JARVIS_HOME", raising=False)
    monkeypatch.setenv("JARVIS_ROOT", str(tmp_path))
    assert RunSlots.for_instance() is None
    async with run_slot(None) as h:
        assert h is None
    assert not (tmp_path / "shared").exists()
    monkeypatch.setenv("JARVIS_HOME", str(tmp_path / "instances" / "alice"))
    slots = RunSlots.for_instance()
    assert slots is not None and slots.lock_dir == tmp_path.resolve() / "shared" / "locks"


def test_daily_budget_resets_at_local_midnight(tmp_path):
    store = UsageStore(tmp_path / "state.db")
    tz = datetime.now().astimezone().tzinfo
    now = datetime(2026, 12, 10, 15, 0, tzinfo=tz)
    clock = {"now": now}
    budget = DailyBudget(store, 1.0, now_fn=lambda: clock["now"])
    store.record("jarvis", "k", None, {}, 0.6, ts=now - timedelta(days=1))  # yesterday: not counted
    store.record("agent", "j", None, {}, 0.5, ts=now - timedelta(hours=1))
    assert not budget.reached()
    store.record("routine", "r", None, {}, 0.5, ts=now - timedelta(minutes=5))
    assert budget.reached()
    assert "$1.00 of $1.00" in budget.notice()
    assert budget.once("chat:a") and not budget.once("chat:a") and budget.once("chat:b")
    clock["now"] = datetime(2026, 12, 11, 0, 1, tzinfo=tz)
    assert not budget.reached()
    assert budget.once("chat:a")  # a new day, a new notice


def test_daily_budget_off_by_default(tmp_path):
    assert DailyBudget.create(UsageStore(tmp_path / "s.db"), None) is None
    assert DailyBudget.create(None, 2.0) is None
