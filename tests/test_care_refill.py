# ruff: noqa: E501
"""Medication refill (A28): run-out estimate from the schedule and pack size, a silent shopping-list entry (and a
prescription todo) about a week before, once per run-out, undo, level off, /meds pack|refilled."""

from __future__ import annotations

from datetime import date, datetime
from types import SimpleNamespace

import pytest
from fakes import DtClock as Clock
from fakes import FakeNotify

from personal_claude_assistant.config import CareConfig
from personal_claude_assistant.core import autonomy as au
from personal_claude_assistant.core.autonomy import Policy
from personal_claude_assistant.core.autonomy_service import Autonomy, set_autonomy
from personal_claude_assistant.core.donelog import DoneLog
from personal_claude_assistant.kitchen.store import KitchenStore
from personal_claude_assistant.routines_care import automations as A
from personal_claude_assistant.routines_care.logic import DAYS, Med, runout
from personal_claude_assistant.routines_care.service import CareService
from personal_claude_assistant.routines_care.store import CareStore
from personal_claude_assistant.todos.store import TodoStore

START = datetime(2026, 12, 1, 7, 0)  # a Tuesday


def med(**kw) -> Med:
    base = dict(id=1, text="Vitamin D", time="08:00", days=DAYS, pack_size=30, per_dose=1.0)
    return Med(**{**base, "supply": 30.0, "supply_day": START.isoformat(), **kw})


def test_runout_daily_one_per_day():
    # 30 tablets counted 12-01 07:00, one at 08:00 daily: the 30th dose is 12-30, the 31st (12-31) is not covered
    assert runout(med(), START) == date(2026, 12, 31)
    assert runout(med(), datetime(2026, 12, 20, 12, 0)) == date(2026, 12, 31)  # same answer later in the pack


def test_runout_weekdays_and_two_per_dose():
    weekdays = ("mon", "tue", "wed", "thu", "fri")
    m = med(days=weekdays, supply=10.0)  # 10 weekday doses from Tue 12-01: 10th dose is Mon 12-14
    assert runout(m, START) == date(2026, 12, 15)
    assert runout(med(per_dose=2.0, supply=10.0), START) == date(2026, 12, 6)  # 5 days of 2


def test_runout_day_stays_once_the_supply_is_gone():
    assert {runout(med(), datetime(2027, 1, d, 12, 0)) for d in range(1, 12)} == {date(2026, 12, 31)}
    big = med(supply=1000.0)  # far away, and still found when it comes near
    assert runout(big, START) is None and runout(big, datetime(2029, 8, 1)) == date(2029, 8, 27)


async def test_an_empty_pack_is_noted_once_not_every_day(env):
    m = env.svc.add("Blood pressure pill", "08:00")
    await env.svc.command(None, f"pack {m.id} 3 1 rx")
    n = 0
    for day in range(1, 12):
        env.clock.t = datetime(2026, 12, day, 9, 0)
        n += await env.svc.refill_check()
        for t in env.todos.list("open"):
            env.todos.update(t.id, status="done")  # the user ticks it off while waiting for the doctor
    assert n == 1


def test_untracked_or_unscheduled_has_no_runout():
    assert runout(med(supply=None), START) is None
    assert runout(med(days=()), START) is None


@pytest.fixture
def env(tmp_path):
    clock = Clock(START)
    todos = TodoStore(tmp_path / "t.db")
    kitchen = SimpleNamespace(store=KitchenStore(tmp_path / "k.db"))
    svc = CareService(
        CareConfig(), CareStore(tmp_path / "care.db"), None, clock, kitchen=kitchen, todos=todos
    )
    A.register(svc)
    auto = Autonomy(Policy(), DoneLog(), FakeNotify())
    set_autonomy(auto)
    yield SimpleNamespace(svc=svc, clock=clock, todos=todos, kitchen=kitchen, auto=auto)
    set_autonomy(None)
    au.unregister_kind(A.KIND)
    todos.close()
    svc.store.close()


def shopping(e) -> list[str]:
    return [i.name if hasattr(i, "name") else i.text for i in e.kitchen.store.shopping()]


async def test_refill_one_week_before_goes_on_the_list_silently(env):
    m = env.svc.add("Vitamin D", "08:00")
    out = await env.svc.command(None, f"pack {m.id} 30")
    assert "30 left" in out and "runs out 2026-12-31" in out
    env.clock.t = datetime(2026, 12, 23, 9, 0)  # 8 days left: too early
    assert await env.svc.refill_check() == 0 and shopping(env) == []
    env.clock.t = datetime(2026, 12, 24, 9, 0)  # 7 days left
    env.svc._refill_day = ""
    assert await env.svc.refill_check() == 1
    assert any("Vitamin D" in n for n in shopping(env))
    assert env.todos.list("open") == []  # no prescription needed
    row = env.auto.log.recent(1)[0]
    assert row["kind"] == A.KIND and row["level"] == "silent" and "runs out in 7 day" in row["title"]
    assert env.auto.notify.sent == []
    env.svc._refill_day = ""
    assert await env.svc.refill_check() == 0  # once per run-out
    assert len(shopping(env)) == 1


async def test_prescription_todo_and_undo(env):
    m = env.svc.add("Blood pressure pill", "08:00")
    await env.svc.command(None, f"pack {m.id} 28 1 rx")
    env.clock.t = datetime(2026, 12, 22, 9, 0)  # 28 doses from 12-01: runs out 12-29
    assert await env.svc.refill_check() == 1
    todo = env.todos.list("open")[0]
    assert todo.text == "Get new prescription: Blood pressure pill" and todo.due == "2026-12-29"
    assert await env.auto.undo(env.auto.log.recent(1)[0]["id"]) == "undone"
    assert env.todos.list("open") == [] and shopping(env) == []
    env.svc._refill_day = ""
    env.clock.t = datetime(2026, 12, 23, 9, 0)
    assert await env.svc.refill_check() == 0 and shopping(env) == []  # undone stays undone


async def test_refilled_pushes_the_runout_out(env):
    m = env.svc.add("Vitamin D", "08:00")
    await env.svc.command(None, f"pack {m.id} 30")
    env.clock.t = datetime(2026, 12, 24, 9, 0)
    await env.svc.refill_check()
    assert "runs out 2027-01-30" in await env.svc.command(None, f"refilled {m.id}")
    assert env.svc.store.get(m.id).refill_for == ""


async def test_level_off_and_no_autonomy_add_nothing(env):
    m = env.svc.add("Vitamin D", "08:00")
    env.svc.set_pack(str(m.id), 30)
    env.clock.t = datetime(2026, 12, 28, 9, 0)
    env.auto.policy.levels = {A.KIND: "off"}
    assert await env.svc.refill_check() == 0 and shopping(env) == [] and env.todos.list(None) == []
    assert "runs out" in env.svc.list_text()  # the estimate stays visible
    set_autonomy(None)
    env.svc._refill_day = ""
    assert await env.svc.refill_check() == 0


async def test_without_a_kitchen_a_todo_holds_the_refill(env):
    env.svc.kitchen = None
    m = env.svc.add("Vitamin D", "08:00")
    env.svc.set_pack(str(m.id), 30)
    env.clock.t = datetime(2026, 12, 28, 9, 0)
    assert await env.svc.refill_check() == 1
    assert env.todos.list("open")[0].text == "Get a new pack: Vitamin D"


async def test_pack_command_errors(env):
    assert "No routine matches" in await env.svc.command(None, "pack 9 30")
    m = env.svc.add("Vitamin D", "08:00")
    assert "Error" in await env.svc.command(None, f"pack {m.id} 0")
    assert "Error" in await env.svc.command(None, f"refilled {m.id}")  # not tracked yet


def test_old_database_gets_the_new_columns(tmp_path):
    import sqlite3

    p = tmp_path / "old.db"
    db = sqlite3.connect(p)
    db.execute(
        "CREATE TABLE care_meds (id INTEGER PRIMARY KEY AUTOINCREMENT, text TEXT NOT NULL,"
        " time TEXT NOT NULL, days TEXT NOT NULL, enabled INTEGER NOT NULL DEFAULT 1)"
    )
    db.execute("INSERT INTO care_meds (text, time, days) VALUES ('x', '08:00', 'mon')")
    db.commit()
    db.close()
    store = CareStore(p)
    m = store.meds()[0]
    assert (m.text, m.pack_size, m.supply, m.needs_rx) == ("x", None, None, False)
    store.close()
