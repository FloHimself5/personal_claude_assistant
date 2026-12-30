# ruff: noqa: E501
"""Checkups due (A25): the list, chat/command/API edits, the silent "Book ... appointment" todo (level off respected,
undo), calendar learning and the My day / This week items. Fakes only."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from types import SimpleNamespace

import pytest
from fakes import FakeNotify
from fastapi import APIRouter, FastAPI
from fastapi.testclient import TestClient

from personal_claude_assistant.calendar_g.client import Event
from personal_claude_assistant.checkups import service as S
from personal_claude_assistant.checkups.feature import CheckupsFeature
from personal_claude_assistant.checkups.service import CheckupService
from personal_claude_assistant.checkups.store import CheckupStore, add_months
from personal_claude_assistant.config import CheckupsConfig
from personal_claude_assistant.core import autonomy as au
from personal_claude_assistant.core.autonomy import Policy
from personal_claude_assistant.core.autonomy_service import Autonomy, set_autonomy
from personal_claude_assistant.core.donelog import DoneLog
from personal_claude_assistant.core.feature import ApiDeps
from personal_claude_assistant.todos.store import TodoStore

NOW = datetime(2026, 12, 11, 9, 0)


class FakeCal:
    tz = None

    def __init__(self, events=()):
        self.evs = list(events)

    async def events(self, start, end):
        return [e for e in self.evs if start.date() <= e.start.date() < end.date()]


def event(title: str, day: date) -> Event:
    at = datetime.combine(day, datetime.min.time()).replace(hour=10)
    return Event("e", "c", "Main", title, at, at + timedelta(hours=1))


@pytest.fixture
def env(tmp_path):
    todos = TodoStore(tmp_path / "todos.db")
    cal = FakeCal()
    svc = CheckupService(CheckupsConfig(), CheckupStore(tmp_path / "c.db"), todos, cal, lambda: NOW)
    auto = Autonomy(Policy(), DoneLog(), FakeNotify())
    set_autonomy(auto)
    yield SimpleNamespace(svc=svc, todos=todos, cal=cal, auto=auto)
    set_autonomy(None)
    for k in S.KINDS:
        au.unregister_kind(k)
    todos.close()
    svc.store.close()


def test_months_and_states(env):
    assert add_months(date(2026, 8, 31), 6) == date(2027, 2, 28)
    svc = env.svc
    svc.add("Dentist", 6, "2026-06-20")  # due 2026-12-20: soon
    svc.add("Eye doctor", 24, "2026-01-05")  # ok
    svc.add("Skin check", 12, "2025-10-01")  # overdue
    svc.add("Car inspection", 24, kind="other")  # no visit recorded
    by = {r["name"]: r for r in svc.rows()}
    assert by["Dentist"]["state"] == "soon" and by["Dentist"]["days_left"] == 9
    assert by["Eye doctor"]["state"] == "ok"
    assert by["Skin check"]["state"] == "overdue"
    assert by["Car inspection"]["state"] == "unknown" and by["Car inspection"]["next_due"] is None
    with pytest.raises(ValueError):
        svc.add("X", 0)
    with pytest.raises(ValueError):
        svc.add("X", 6, "yesterday")


async def test_chat_style_edits(env):
    svc = env.svc
    assert "Added #1" in await svc.command(None, "add Dentist every 6 months last 2026-01-10")
    assert "Added #2" in await svc.command(None, "add Eye doctor every 2 years")
    assert "every 2 years" in svc.list_text()
    out = await svc.command(None, "done dentist")
    assert "next 2027-06-11" in out
    assert "next" in await svc.command(None, "done 1 2026-12-01")
    assert svc.edit("eye", every_months=12).every_months == 12
    assert "Error" in await svc.command(None, "done nobody")
    assert await svc.command(None, "rm 2") == "Removed."


async def test_due_soon_creates_a_silent_todo_once(env):
    svc = env.svc
    c = svc.add("Dentist", 6, "2026-06-20")
    svc.add("Eye doctor", 24, "2026-06-20")  # far away
    assert await svc.book_due() == 1
    todo = env.todos.list("open")[0]
    assert todo.text == "Book Dentist appointment" and todo.due == "2026-12-20"
    row = env.auto.log.recent(5)[0]
    assert row["kind"] == S.BOOK and row["level"] == "silent" and row["state"] == "done"
    assert env.auto.notify.sent == []  # silent: no notification
    assert await svc.book_due() == 0 and len(env.todos.list("open")) == 1
    env.todos.update(todo.id, status="done")  # done or deleted: not made again for this due date
    assert await svc.book_due() == 0 and len(env.todos.list(None)) == 1
    svc.done(c.id)  # the visit happened: the next due date moves, nothing open
    assert svc.store.get(c.id).todo_id is None


async def test_done_closes_the_open_todo(env):
    svc = env.svc
    c = svc.add("Dentist", 6, "2026-06-20")
    await svc.book_due()
    svc.done(c.id)
    assert env.todos.list("open") == [] and svc.store.get(c.id).next_due == add_months(NOW.date(), 6)


async def test_undo_removes_the_todo(env):
    svc = env.svc
    svc.add("Dentist", 6, "2026-06-20")
    await svc.book_due()
    rid = env.auto.log.recent(1)[0]["id"]
    assert await env.auto.undo(rid) == "undone"
    assert env.todos.list("open") == []
    assert await svc.book_due() == 0 and env.todos.list("open") == []  # undone stays undone


async def test_level_off_creates_nothing(env):
    env.auto.policy.levels = {S.BOOK: "off", S.LEARN: "off"}
    env.svc.add("Dentist", 6, "2026-06-20")
    env.cal.evs = [event("Dentist", date(2026, 12, 1))]
    await env.svc.check()
    assert env.todos.list(None) == [] and env.svc.rows()[0]["last_done"] == "2026-06-20"
    assert env.auto.log.recent(5) == []


async def test_without_autonomy_nothing_happens(env):
    set_autonomy(None)
    env.svc.add("Dentist", 6, "2026-06-20")
    await env.svc.check()
    assert env.todos.list(None) == []


async def test_learns_the_last_visit_from_the_calendar(env):
    svc = env.svc
    svc.add("Dentist", 6, "2026-01-10", match="dentist,zahnarzt")
    svc.add("Eye doctor", 24, "2025-01-01")
    env.cal.evs = [
        event("Zahnarzt Dr. Sam", date(2026, 11, 20)),
        event("Dentist (old)", date(2026, 10, 1)),
        event("Eye doctor", date(2026, 12, 11)),  # today: not a past visit
        event("Lunch", date(2026, 11, 22)),
    ]
    assert await svc.learn_from_calendar() == 1
    by = {r["name"]: r for r in svc.rows()}
    assert by["Dentist"]["last_done"] == "2026-11-20" and by["Eye doctor"]["last_done"] == "2025-01-01"
    row = env.auto.log.recent(1)[0]
    assert row["kind"] == S.LEARN and row["level"] == "silent"


async def test_no_calendar_connected_is_not_an_error(env, caplog):
    env.svc.add("Dentist", 6, "2026-01-10")
    env.cal.available = lambda: False
    env.cal.events = None  # must not be asked
    assert await env.svc.learn_from_calendar() == 0
    assert not caplog.records


def test_today_and_week_items(env):
    svc = env.svc
    svc.add("Dentist", 6, "2026-06-20")  # due in 9 days
    svc.add("Skin check", 12, "2025-10-01")  # overdue
    svc.add("GP check-up", 24, "2025-12-15")  # due 2027-12-15: far
    items = svc.today_items(NOW)
    assert [i["title"] for i in items] == ["Checkup due: Skin check"] and "overdue" in items[0]["detail"]
    wk = svc.week_items(date(2026, 12, 12), 14)
    assert [w["title"] for w in wk] == ["Checkup due: Dentist"] and wk[0]["date"] == "2026-12-20"


def test_api(tmp_path):
    f = CheckupsFeature()
    f.svc = CheckupService(CheckupsConfig(), CheckupStore(tmp_path / "c.db"), now=lambda: NOW)
    router = APIRouter(prefix="/api/v1")
    f.api_routes(router, ApiDeps(auth=lambda: "device"))
    app = FastAPI()
    app.include_router(router)
    c = TestClient(app)
    assert c.get("/api/v1/checkups").json() == {"checkups": []}
    r = c.post("/api/v1/checkups", json={"name": "Dentist", "every_months": 6, "last_done": "2026-06-20"})
    assert r.status_code == 200 and r.json()["next_due"] == "2026-12-20"
    assert c.post("/api/v1/checkups", json={"name": "X", "every_months": 0}).status_code == 400
    cid = r.json()["id"]
    assert c.patch(f"/api/v1/checkups/{cid}", json={"every_months": 12}).json()["next_due"] == "2027-06-20"
    done = c.post(f"/api/v1/checkups/{cid}/done", json={"date": "2026-12-01"}).json()
    assert done["last_done"] == "2026-12-01" and done["state"] == "ok"
    assert c.post("/api/v1/checkups/99/done").status_code == 404
    assert c.delete(f"/api/v1/checkups/{cid}").json() == {"ok": True}
    assert c.get("/api/v1/checkups").json()["checkups"] == []
    f.svc.store.close()


async def test_done_command_with_a_name_of_several_words(env):
    env.svc.add("Eye doctor", 12)
    c = env.svc.add("Skin check", 24)
    assert (await env.svc.command(None, "done eye doctor")).startswith("Noted: Eye doctor done 2026-")
    assert "done 2026-11-02" in await env.svc.command(None, "done eye doctor 2026-11-02")
    assert "Skin check done 2026-11-03" in await env.svc.command(None, f"done {c.id} 2026-11-03")
    assert "Error" in await env.svc.command(None, "done skin check 03.11.")


async def test_undo_keeps_a_todo_the_user_already_had(env):
    mine = env.todos.add("Book Dentist appointment", source="app")
    env.svc.add("Dentist", 6, "2026-06-20")
    await env.svc.book_due()
    assert await env.auto.undo(env.auto.log.recent(1)[0]["id"]) == "undone"
    assert [t.id for t in env.todos.list("open")] == [mine.id]
