"""Inbox (accept/drop), the kiosk selection and the slipped field (todos wave 2)."""

from datetime import datetime, timedelta

import httpx
import pytest
from fastapi import FastAPI

from personal_claude_assistant.app_api.api import app_api_router
from personal_claude_assistant.app_api.devices import DeviceStore
from personal_claude_assistant.channels.app_ch import AppChannel
from personal_claude_assistant.channels.app_log import AppLog
from personal_claude_assistant.todos.kiosk_view import kiosk_todos, short_title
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
    db.execute("INSERT INTO todos (text, horizon, created_at) VALUES ('Old mail item', 'short', '2026-01-01')")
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
    assert len(out["items"]) == 7 and out["today"] == 10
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
        assert [i["text"] for i in k["items"]] == ["Take out the bins"]  # the accepted bill-ish mail item is automation
        assert (await c.post(f"/api/v1/todos/{mail.id}/drop", headers=kauth)).status_code == 403
    store.close()
