"""Inbox (accept/drop), the kiosk selection and the slipped field (todos wave 2)."""

from datetime import datetime, timedelta

import httpx
import pytest
from fastapi import FastAPI

from personal_claude_assistant.app_api.api import app_api_router
from personal_claude_assistant.app_api.devices import DeviceStore
from personal_claude_assistant.channels.app_ch import AppChannel
from personal_claude_assistant.channels.app_log import AppLog
from personal_claude_assistant.todos.kiosk_view import kiosk_todos, kiosk_todos_text, short_title
from personal_claude_assistant.todos.store import TodoStore

NOW = datetime.now().replace(hour=10, minute=0, second=0, microsecond=0)


def day(n: int) -> str:
    return f"{NOW + timedelta(days=n):%Y-%m-%d}"


@pytest.fixture
def store(tmp_path):
    s = TodoStore(tmp_path / "state.db")
    yield s
    s.close()


def test_automation_items_wait_in_the_inbox(store):
    a = store.add("Pay the invoice", due=day(5), source="mail_auto")
    mine = store.add("Call the bank", source="chat")
    clicked = store.add("Added by a button", source="routine")
    assert [t.id for t in store.list()] == [mine.id, clicked.id]
    assert [t.id for t in store.list(inbox=True)] == [a.id]
    store.accept(a.id)
    assert a.id in [t.id for t in store.list()] and store.list(inbox=True) == []
    b = store.add("Pack the charger", source="travel_auto")
    dropped = store.drop(b.id)
    assert dropped and dropped.archived_at and store.list(inbox=True) == []
    assert store.get(b.id) is not None  # archived, not deleted
    assert store.accept(9999) is None and store.drop(9999) is None


def test_bill_from_automation_is_accepted_and_shown_five_days_before(store):
    t = store.add("Pay rent", due=day(20), source="mail_auto", kind="bill")
    assert t.accepted_at and t.show_from == f"{day(15)} 00:00"
    assert store.list() == [] and [x.id for x in store.list(include_hidden=True)] == [t.id]


def test_accepted_at_migration_is_idempotent(tmp_path):
    import sqlite3

    path = tmp_path / "old.db"
    db = sqlite3.connect(path)
    db.execute(
        "CREATE TABLE todos (id INTEGER PRIMARY KEY AUTOINCREMENT, text TEXT NOT NULL, horizon TEXT NOT NULL,"
        " due TEXT NULL, status TEXT NOT NULL DEFAULT 'open', created_at TEXT, done_at TEXT)"
    )
    db.execute(
        "INSERT INTO todos (text, horizon, created_at) VALUES ('Old mail item', 'short', '2026-01-01')"
    )
    db.commit()
    db.close()
    s = TodoStore(path)
    s.close()
    s = TodoStore(path)  # second open: nothing breaks, nothing re-migrates
    (t,) = s.list()
    assert t.accepted_at  # rows from before the column were already on the list
    s.close()


def test_kiosk_selection_is_household_safe_and_short(store):
    store.add("Take out the bins", due=day(0), source="chat")
    store.add("x" * 200, due=day(-1), source="app")
    store.add("Old thing", due=day(-9), source="app")
    store.add("Tax return", due=day(0), source="app", project="Private")
    store.add("Pay invoice", due=day(0), source="app", kind="bill")
    store.add("Idea for later", due=day(0), source="chat", kind="idea")
    store.add("Pack the charger", due=day(0), source="travel_auto")
    store.add("Not due", due=day(4), source="chat")
    store.add("No date", source="chat")
    out = kiosk_todos(store.list("open"), NOW)
    texts = [i["text"] for i in out["items"]]
    assert texts[0].startswith("xxx") and texts[0].endswith("…") and len(texts[0]) <= 60
    assert texts[1:] == ["Take out the bins"]
    assert out["items"][0]["overdue"] and out["items"][1]["today"]
    assert out["slipped"] == 1 and out["slipped_items"] == ["Old thing"]
    assert out["today"] == 2


def test_kiosk_selection_caps_rows(store):
    for i in range(10):
        store.add(f"Chore number {i}", due=day(0), source="chat")
    out = kiosk_todos(store.list("open"), NOW)
    assert len(out["items"]) == 7 and out["today"] == 10 == 7 + out["more"]
    store.add("Old thing", due=day(-9), source="app")
    out, said = kiosk_todos(store.list("open"), NOW), kiosk_todos_text(store.list("open"), NOW).splitlines()
    assert (out["today"], out["more"], out["slipped"]) == (10, 3, 1)  # the slipped one is in neither
    assert sum(ln.startswith("- ") for ln in said) == 7 and said[7] == "and 3 more due"
    assert short_title("a  b\nc") == "a b c"


@pytest.fixture
def parts(tmp_path):
    log = AppLog(tmp_path / "app.db", keep_events=20)
    ch = AppChannel(log, "42")
    devices = DeviceStore(tmp_path / "app.db")
    phone, _ = devices.redeem(devices.new_code("42")[0], "Pixel")
    kiosk, _ = devices.redeem(devices.new_code("42", role="kiosk")[0], "Wall")
    yield ch, devices, {"Authorization": f"Bearer {phone}"}, {"Authorization": f"Bearer {kiosk}"}
    log.close()
    devices.close()


async def test_api_inbox_accept_drop_and_kiosk(parts, tmp_path):
    ch, devices, auth, kauth = parts
    store = TodoStore(tmp_path / "t.db")
    store.add("Take out the bins", due=day(0), source="chat")
    mail = store.add("Pay the invoice", due=day(0), source="mail_auto")
    gift = store.add("Gift for a friend", source="birthday")
    old = store.add("Slipping thing", due=day(-5), source="app")
    app = FastAPI()
    app.include_router(app_api_router(ch, devices, todos=store))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        r = (await c.get("/api/v1/todos", headers=auth)).json()
        assert {i["text"] for i in r["items"]} == {"Take out the bins", "Slipping thing"} and r["inbox"] == 2
        assert [i["slipped"] for i in r["items"] if i["id"] == old.id] == [True]
        inbox = (await c.get("/api/v1/todos?inbox=true", headers=auth)).json()
        assert {i["id"] for i in inbox["items"]} == {mail.id, gift.id}
        acc = await c.post(f"/api/v1/todos/{mail.id}/accept", headers=auth)
        assert acc.status_code == 200 and acc.json()["inbox"] == 1
        drp = await c.post(f"/api/v1/todos/{gift.id}/drop", headers=auth)
        assert drp.json()["inbox"] == 0 and drp.json()["todo"]["archived"]
        assert (await c.post("/api/v1/todos/999/accept", headers=auth)).status_code == 404
        # the kiosk gets only the safe selection and cannot accept or drop
        k = (await c.get("/api/v1/todos", headers=kauth)).json()
        assert k["kiosk"] is True and k["slipped"] == 1
        assert [i["text"] for i in k["items"]] == ["Take out the bins"]
        assert (await c.post(f"/api/v1/todos/{mail.id}/drop", headers=kauth)).status_code == 403
    store.close()


# ---- what a kiosk says: only what its screen shows


def _mixed(store):
    store.add("Take out the bins", due=day(0), source="chat")
    store.add("Water the plants", due=day(-1), source="app")
    store.add("Secret present", due=day(0), source="app", project="Private")
    store.add("Pack the charger", due=day(0), source="travel_auto")
    store.accept(store.add("Reply to the landlord", due=day(0), source="mail_auto").id)
    store.add("Pay invoice", due=day(0), source="app", kind="bill")
    store.add("Not due yet", due=day(4), source="chat")
    store.add("No date", source="chat")


def test_kiosk_says_only_what_the_screen_shows(store):
    _mixed(store)
    text = kiosk_todos_text(store.list("open"), NOW)
    assert text.splitlines() == ["- Water the plants (overdue)", "- Take out the bins (today)"]


def test_kiosk_counts_leave_out_private_ones(store):
    for i in range(9):
        store.add(f"Chore number {i}", due=day(0), source="chat")
        store.add(f"Secret number {i}", due=day(0), source="chat", project="private")
    store.add("Old thing", due=day(-9), source="app")
    store.add("Old secret", due=day(-9), source="app", project="private")
    lines = kiosk_todos_text(store.list("open"), NOW).splitlines()
    assert len(lines) == 9 and all(ln.startswith("- Chore") for ln in lines[:7])
    assert lines[7:] == ["and 2 more due", "1 slipped (more than 3 days late)"]


def test_kiosk_does_not_hint_at_hidden_todos(store):
    store.add("Secret present", due=day(0), source="app", project="Private")
    store.accept(store.add("Reply to the landlord", due=day(0), source="mail_auto").id)
    assert kiosk_todos_text(store.list("open"), NOW) == "Nothing due today."


async def _call(server, name, args):
    entry = server["instance"].get_request_handler("tools/call")
    result = await entry.handler(None, entry.params_type(name=name, arguments=args))
    return result.content[0].text


async def test_kiosk_session_gets_only_the_screen_tool_and_the_phone_keeps_its_own(store, tmp_path):
    from personal_claude_assistant.config import AgentConfig
    from personal_claude_assistant.core.agent import MasterAgent
    from personal_claude_assistant.core.feature import ChatRef
    from personal_claude_assistant.core.sessions import SessionStore
    from personal_claude_assistant.todos.feature import TodosUpkeepFeature

    _mixed(store)
    feature = TodosUpkeepFeature()
    feature.store = store

    def turn_servers(key):
        extra = feature.turn_servers(ChatRef("app", key.partition(":")[2], key))
        return {n: s for n, (s, _) in extra.items()}, [t for _, names in extra.values() for t in names]

    cfg = AgentConfig(workspace=tmp_path / "ws")
    agent = MasterAgent(cfg, SessionStore(tmp_path / "s.db"), todo_store=store, turn_servers=turn_servers)
    kiosk = agent._options(None, "p", None, session_key="app:kiosk:7")
    assert set(kiosk.mcp_servers) == {"kiosk_todos"}
    assert kiosk.allowed_tools == ["mcp__kiosk_todos__list_todos"]
    for args in ({}, {"status": "all"}, {"project": "Private"}):
        text = await _call(kiosk.mcp_servers["kiosk_todos"], "list_todos", args)
        assert "Take out the bins" in text and "Secret" not in text and "landlord" not in text
    phone = agent._options(None, "p", None, session_key="app:42")
    assert "mcp__todos__list_todos" in phone.allowed_tools and "kiosk_todos" not in phone.mcp_servers
    assert "Secret present" in await _call(phone.mcp_servers["todos"], "list_todos", {"status": "all"})
