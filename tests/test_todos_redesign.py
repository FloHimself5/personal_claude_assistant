"""Todo redesign: projects, priority, repeat, reminders, quick add, focus, chat card."""

import sqlite3
from datetime import datetime, timedelta
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI
from test_core import FakeAgent, FakeChannel, msg
from test_todos_api import client, parts  # noqa: F401  (fixture)

from personal_claude_assistant.config import RemindersConfig
from personal_claude_assistant.core.router import Router
from personal_claude_assistant.reminders.service import ReminderService, ReminderStore, due_reminders
from personal_claude_assistant.todos.format import focus_todos, format_card
from personal_claude_assistant.todos.parse import parse_quick
from personal_claude_assistant.todos.store import TodoStore, next_occurrence
from personal_claude_assistant.tools.todos import add_todo, list_todos, update_todo

NOW = datetime(2026, 12, 12, 10, 0)  # a Saturday


@pytest.fixture
def store(tmp_path: Path):
    s = TodoStore(tmp_path / "state.db")
    yield s
    s.close()


def test_migration_adds_columns_to_old_table(tmp_path):
    db = sqlite3.connect(tmp_path / "state.db")
    db.execute(
        "CREATE TABLE todos (id INTEGER PRIMARY KEY AUTOINCREMENT, text TEXT NOT NULL, horizon TEXT NOT NULL,"
        " due TEXT NULL, status TEXT NOT NULL DEFAULT 'open', created_at TEXT, done_at TEXT)"
    )
    db.execute("INSERT INTO todos (text, horizon) VALUES ('old', 'short')")
    db.commit()
    db.close()
    s = TodoStore(tmp_path / "state.db")
    t = s.get(1)
    assert (t.project, t.priority, t.repeat, t.remind_at) == (None, "none", "none", None)
    s.close()


def test_projects_and_filter(store):
    store.add("a", project="#Errands")
    store.add("b", project="errands")
    store.add("c", project="Work")
    store.add("d")
    done = store.add("e", project="Work")
    store.update(done.id, status="done")
    assert [(p["name"].lower(), p["open"]) for p in store.projects()] == [("errands", 2), ("work", 1)]
    assert [t.text for t in store.list(project="ERRANDS")] == ["a", "b"]


def test_validation(store):
    with pytest.raises(ValueError):
        store.add("x", priority="urgent")
    with pytest.raises(ValueError):
        store.add("x", repeat="yearly")
    with pytest.raises(ValueError):
        store.add("x", remind_at="2026-12-12")


@pytest.mark.parametrize(
    ("due", "rule", "expected"),
    [
        ("2026-01-31", "monthly", "2026-02-28"),
        ("2024-01-31", "monthly", "2024-02-29"),
        ("2026-12-31 09:00", "monthly", "2027-01-31 09:00"),
        ("2026-12-12", "daily", "2026-12-13"),
        ("2026-12-12", "weekly", "2026-12-19"),
        ("2026-12-11", "weekdays", "2026-12-14"),  # Friday -> Monday
        ("2026-12-12 08:30", "weekdays", "2026-12-14 08:30"),
    ],
)
def test_next_occurrence(due, rule, expected):
    assert next_occurrence(due, rule) == expected


def test_completing_repeating_todo_spawns_next(store):
    t = store.add("water", due="2099-01-31", project="home", priority="high", repeat="monthly")
    done = store.update(t.id, status="done")
    assert done.status == "done"
    nxt = store.last_spawned
    assert (nxt.due, nxt.project, nxt.priority, nxt.repeat, nxt.status) == (
        "2099-02-28",
        "home",
        "high",
        "monthly",
        "open",
    )
    store.update(t.id, text="renamed")  # not a completion: nothing spawned
    assert store.last_spawned is None
    store.update(t.id, status="done")  # already done: no second spawn
    assert store.last_spawned is None
    assert len(store.list("open")) == 1


def test_late_completion_skips_past_occurrences(store):
    t = store.add("old", due="2020-01-01", repeat="daily")
    store.update(t.id, status="done")
    assert store.last_spawned.due > f"{datetime.now():%Y-%m-%d}"


def test_repeat_shifts_reminder(store):
    t = store.add("x", due="2099-03-01 09:00", repeat="weekly", remind_at="2099-03-01 08:00")
    store.update(t.id, status="done")
    assert store.last_spawned.remind_at == "2099-03-08 08:00"


def test_repeat_completed_late_keeps_the_reminder_with_its_due_date(store):
    """It used to move one step only: from then on it lay in the past and never fired again."""
    d0 = datetime.now().date() - timedelta(days=5)
    t = store.add("water", due=f"{d0}", repeat="daily", remind_at=f"{d0} 09:00")
    store.update(t.id, status="done")
    nxt = store.last_spawned
    assert nxt.remind_at == f"{nxt.due} 09:00" and nxt.due > f"{datetime.now():%Y-%m-%d}"
    t = store.add("stretch", repeat="daily", remind_at=f"{d0} 09:00")
    store.update(t.id, status="done")
    assert store.last_spawned.remind_at > f"{datetime.now():%Y-%m-%d %H:%M}"


def test_non_repeating_spawns_nothing(store):
    t = store.add("x", due="2099-03-01")
    store.update(t.id, status="done")
    assert store.last_spawned is None and store.list("open") == []


# ---- reminders ------------------------------------------------------------------------------------


def test_remind_at_fires_once_and_not_before(store):
    t = store.add("call", remind_at="2026-12-12 10:30")
    cfg = RemindersConfig()
    assert due_reminders([t], datetime(2026, 12, 12, 10, 29), cfg, set()) == []
    (r,) = due_reminders([t], datetime(2026, 12, 12, 10, 31), cfg, set())
    assert r.kind == "remind" and "call" in r.text
    assert due_reminders([t], datetime(2026, 12, 12, 10, 31), cfg, {r.key}) == []
    assert due_reminders([t], datetime(2026, 12, 14, 10, 31), cfg, set()) == []  # stale: dropped


async def test_remind_survives_restart(store, tmp_path):
    store.add("call", remind_at="2026-12-12 10:30")
    sent: list[str] = []

    async def send(text: str) -> None:
        sent.append(text)

    def service() -> ReminderService:
        return ReminderService(store, ReminderStore(tmp_path / "state.db"), send, RemindersConfig())

    now = datetime(2026, 12, 12, 10, 45)
    await service().tick(now)
    await service().tick(now)  # a "restarted" service reads the sent keys from the db
    assert len(sent) == 1 and "call" in sent[0]


# ---- quick add ------------------------------------------------------------------------------------


def test_quick_full_sentence():
    p = parse_quick("buy milk tomorrow 18:00 !high every week #errands", NOW)
    assert p == {
        "text": "buy milk",
        "due": "2026-12-13 18:00",
        "priority": "high",
        "repeat": "weekly",
        "project": "errands",
        "remind_at": None,
    }


@pytest.mark.parametrize(
    ("text", "due", "repeat"),
    [
        ("call mum today", "2026-12-12", "none"),
        ("call mum heute um 18 Uhr", "2026-12-12 18:00", "none"),
        ("Müll morgen", "2026-12-13", "none"),
        ("x übermorgen", "2026-12-14", "none"),
        ("x on monday", "2026-12-14", "none"),
        ("x am Freitag", "2026-12-18", "none"),
        ("x saturday", "2026-12-19", "none"),  # today is Saturday: the next one
        ("x every monday", "2026-12-14", "weekly"),
        ("x jeden Tag", None, "daily"),
        ("x täglich", None, "daily"),
        ("x every month", None, "monthly"),
        ("x werktags", None, "weekdays"),
        ("x at 6pm", "2026-12-12 18:00", "none"),
        ("x 09:00", "2026-12-13 09:00", "none"),  # already past today
        ("x 2026-12-24", "2026-12-24", "none"),
        ("x 24.12.", "2026-12-24", "none"),
        ("x 1.1.", "2027-01-01", "none"),
    ],
)
def test_quick_dates_and_repeat(text, due, repeat):
    p = parse_quick(text, NOW)
    assert (p["due"], p["repeat"], p["text"]) == (due, repeat, "x" if text.startswith("x") else p["text"])


def test_quick_priority_and_reminder():
    assert parse_quick("pay rent wichtig", NOW)["priority"] == "high"
    assert parse_quick("nap !low", NOW)["priority"] == "low"
    p = parse_quick("pay tomorrow remind 17:30", NOW)
    assert (p["due"], p["remind_at"], p["text"]) == ("2026-12-13", "2026-12-13 17:30", "pay")


def test_quick_empty_text_rejected():
    with pytest.raises(ValueError):
        parse_quick("tomorrow !high #x", NOW)


def test_chat_tool_add_and_update(store):
    assert add_todo(store, {"text": "milk tomorrow !high #home", "quick": True}) == "Added #1."
    t = store.get(1)
    assert (t.text, t.priority, t.project) == ("milk", "high", "home")
    assert (
        add_todo(store, {"text": "plain", "project": "work", "priority": "low", "repeat": "daily"})
        == "Added #2."
    )
    assert store.get(2).repeat == "daily"
    assert add_todo(store, {"text": "xyz", "priority": "bogus"}).startswith("Error")
    assert update_todo(store, {"id": 2, "status": "done"}).startswith("Updated #2. Next #3")
    assert "#home" in list_todos(store, {"project": "home"})


# ---- focus + card ---------------------------------------------------------------------------------


def test_focus_ranking(store):
    plain = store.add("plain")
    soon = store.add("soon", remind_at="2026-12-12 11:00")
    later = store.add("later", remind_at="2026-12-15 11:00")
    today = store.add("today", due="2026-12-12 18:00")
    high = store.add("high", priority="high")
    over = store.add("overdue", due="2026-12-01")
    over_low = store.add("overdue low", due="2026-12-02", priority="low")
    top, more = focus_todos(store.list("open"), NOW)
    assert [t.id for t in top] == [over_low.id, over.id, high.id]
    assert more == 4
    rest, _ = focus_todos([plain, soon, later, today], NOW)
    assert [t.id for t in rest] == [today.id, soon.id, later.id]


def test_card_text(store):
    for i in range(5):
        store.add(f"t{i}")
    text, top = format_card(store.list("open"), NOW)
    assert len(top) == 3 and "and 2 more" in text
    assert format_card([], NOW) == ("No open todos.", [])


async def test_router_card_has_done_buttons(store):
    ch = FakeChannel()
    router = Router(FakeAgent(), {"fake": ch}, {"fake": {"1"}}, todo_store=store)
    for i in range(4):
        store.add(f"t{i}")
    await router.handle(msg("/todos"))
    text, labels, _, _ = ch.actions[0]
    assert "and 1 more" in text and list(labels) == ["Done #1", "Done #2", "Done #3"]
    await router._done_action({"id": 1})
    assert store.get(1).status == "done"
    await router.handle(msg("/todos all"))
    assert "**" in ch.sent[-1].text


# ---- API --------------------------------------------------------------------------------------------


async def test_api_quick_projects_and_repeat(parts, tmp_path):  # noqa: F811
    store = TodoStore(tmp_path / "state.db")
    auth = parts[2]
    async with client(parts, todos=store) as c:
        r = await c.post(
            "/api/v1/todos/quick", headers=auth, json={"text": "buy milk tomorrow 18:00 !high #errands"}
        )
        todo = r.json()["todo"]
        assert (todo["text"], todo["priority"], todo["project"], todo["repeat"]) == (
            "buy milk",
            "high",
            "errands",
            "none",
        )
        assert todo["due"].endswith("18:00")
        assert (await c.post("/api/v1/todos/quick", headers=auth, json={"text": "#x"})).status_code == 400
        await c.post(
            "/api/v1/todos", headers=auth, json={"text": "run", "repeat": "daily", "due": "2099-01-01"}
        )
        p = (await c.get("/api/v1/todos/projects", headers=auth)).json()
        assert p == {"projects": [{"name": "errands", "open": 1}], "none_open": 1}
        got = (await c.get("/api/v1/todos?project=Errands", headers=auth)).json()
        assert [i["text"] for i in got["items"]] == ["buy milk"]
        done = (await c.patch("/api/v1/todos/2", headers=auth, json={"done": True})).json()
        assert done["todo"]["done"] and done["next"]["due"] == "2099-01-02"
        bad = await c.patch("/api/v1/todos/1", headers=auth, json={"priority": "x"})
        assert bad.status_code == 400
        cleared = (await c.patch("/api/v1/todos/1", headers=auth, json={"project": None})).json()
        assert cleared["todo"]["project"] is None and cleared["next"] is None
    store.close()


async def test_today_focus(store):
    from personal_claude_assistant.app_api.today import TodayFeed

    for i in range(5):
        store.add(f"t{i}", priority="high" if i == 4 else None)
    feed = TodayFeed(todos=store, now_fn=lambda: NOW.astimezone())
    d = await feed.get()
    assert [f["text"] for f in d["focus"]][0] == "t4" and d["more"] == 2
    assert {"id", "priority", "project", "repeat", "remind_at"} <= set(d["focus"][0])


_ = (httpx, FastAPI)


def test_monthly_from_the_31st_comes_back_to_the_31st(store):
    """The day it was meant for is remembered: February's 28th is a stopgap, not the new day."""
    t = store.add("rent", due="2099-01-31", repeat="monthly", remind_at="2099-01-30 09:00")
    seen = []
    for _ in range(4):
        store.update(t.id, status="done")
        t = store.last_spawned
        seen.append((t.due, t.remind_at))
    assert seen == [
        ("2099-02-28", "2099-02-28 09:00"),
        ("2099-03-31", "2099-03-30 09:00"),
        ("2099-04-30", "2099-04-30 09:00"),
        ("2099-05-31", "2099-05-30 09:00"),
    ]


def test_monthly_keeps_its_day_until_the_date_is_really_changed(store):
    t = store.add("rent", due="2099-01-31", repeat="monthly")
    store.update(t.id, status="done")
    feb = store.last_spawned
    store.update(
        feb.id, text="pay rent", due="2099-02-28", repeat="monthly"
    )  # the edit form sends all fields
    store.update(feb.id, status="done")
    mar = store.last_spawned
    assert mar.due == "2099-03-31"
    store.update(mar.id, due="2099-03-28")  # moved by the user: the 28th from now on
    store.update(mar.id, status="done")
    assert store.last_spawned.due == "2099-04-28"
    store.update(store.last_spawned.id, status="done")
    assert store.last_spawned.due == "2099-05-28"


def test_monthly_day_in_an_existing_database(tmp_path):
    path = tmp_path / "old.db"
    s = TodoStore(path)
    s.add("rent", due="2099-01-31", repeat="monthly")
    for col in ("due_day", "remind_day"):  # as written by an older version
        s._db.execute(f"ALTER TABLE todos DROP COLUMN {col}")
    s._db.commit()
    s.close()
    s = TodoStore(path)
    (t,) = s.list()
    for _ in range(2):
        s.update(t.id, status="done")
        t = s.last_spawned
    assert t.due == "2099-03-31"
    s.close()
