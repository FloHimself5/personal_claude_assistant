"""R11: replayed offline-queue writes (same client_id) are ignored for weeks, failed ones are not."""

import sqlite3
from datetime import datetime, timedelta
from typing import Annotated, Any

import httpx
import pytest
from fastapi import APIRouter, Depends, FastAPI

from personal_claude_assistant.app_api.dedupe import TTL_S, ClientIds
from personal_claude_assistant.kitchen.api import add_kitchen_routes
from personal_claude_assistant.kitchen.service import KitchenService
from personal_claude_assistant.kitchen.store import KitchenStore
from personal_claude_assistant.notes.store import NotesStore
from personal_claude_assistant.todos.api import add_todo_routes
from personal_claude_assistant.todos.store import TodoStore
from personal_claude_assistant.util.clock import written_at

AUTHED = Annotated[Any, Depends(lambda: None)]


def test_first_time_and_ttl():
    now = [1000.0]
    ids = ClientIds(clock=lambda: now[0])
    assert ids.first_time("a", "x") and not ids.first_time("a", "x")
    assert ids.first_time("b", "x")  # scope separates
    assert ids.first_time("a", None) and ids.first_time("a", None)  # no id: never deduped
    now[0] += TTL_S + 1
    assert ids.first_time("a", "x")


def test_survives_restart_via_sqlite(tmp_path):
    path = tmp_path / "d.db"
    assert ClientIds(sqlite3.connect(path)).first_time("a", "x")
    assert not ClientIds(sqlite3.connect(path)).first_time("a", "x")


async def test_shopping_add_replay_adds_once(tmp_path):
    svc = KitchenService(KitchenStore(tmp_path / "k.db"))
    body = {"action": "add", "items": [{"name": "Milk"}], "client_id": "c-1"}

    async def read_json(request, cap):
        return body

    app = FastAPI()
    router = APIRouter(prefix="/api/v1")
    add_kitchen_routes(router, svc, AUTHED, read_json, 1000)
    app.include_router(router)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        for _ in range(2):
            r = await c.post("/api/v1/kitchen/shopping")
            assert r.status_code == 200
        assert len(r.json()["items"]) == 1
        body.update(client_id="c-2", items=[{"name": "Bread"}])
        assert len((await c.post("/api/v1/kitchen/shopping")).json()["items"]) == 2


def test_ids_are_kept_for_weeks_and_old_ones_go(tmp_path):
    now = [1000.0]
    db = sqlite3.connect(tmp_path / "d.db")
    # the table of a server up to 0.8.9 (and what such a server writes after a rollback)
    db.execute("CREATE TABLE client_ids (key TEXT PRIMARY KEY, ts REAL NOT NULL)")
    db.execute("INSERT INTO client_ids (key, ts) VALUES ('a:old', 1000)")
    ids = ClientIds(db, clock=lambda: now[0])
    assert ids.get("a", "old") == {} and ids.get("a", "new") is None
    ids.record("a", "new", {"id": 7})
    now[0] += 31 * 86400
    assert ClientIds(db, clock=lambda: now[0]).get("a", "new") == {"id": 7}
    now[0] += 31 * 86400
    ids.record("a", "later")
    assert [r[0] for r in db.execute("SELECT key FROM client_ids")] == ["a:later"]


def _app(add):
    async def read_json(request, cap):
        return await request.json()

    app = FastAPI()
    router = APIRouter()
    add(router, read_json)
    app.include_router(router)
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    return httpx.AsyncClient(transport=transport, base_url="http://t")


def _full(*a, **kw):
    raise sqlite3.OperationalError("database or disk is full")


async def test_a_failed_shopping_add_is_not_taken_for_done(tmp_path, monkeypatch):
    st = KitchenStore(tmp_path / "k.db")
    body = {"action": "add", "items": [{"name": "Milk"}], "client_id": "c-1"}
    async with _app(lambda r, j: add_kitchen_routes(r, KitchenService(st), AUTHED, j, 1000)) as c:
        with monkeypatch.context() as m:
            m.setattr(st, "shopping_add", _full)
            assert (await c.post("/kitchen/shopping", json=body)).status_code == 500
        first = (await c.post("/kitchen/shopping", json=body)).json()
        again = (await c.post("/kitchen/shopping", json=body)).json()
    assert [i["text"] for i in first["items"]] == ["Milk"] and len(again["items"]) == 1
    assert first["added"] == again["added"] == [first["items"][0]["id"]]  # which row to tick, also on a retry


async def test_cancelled_shopping_add_takes_back_only_its_own_row(tmp_path):
    st = KitchenStore(tmp_path / "k.db")
    bread = st.shopping_add("Bread")

    async def post(**body):
        return (await c.post("/kitchen/shopping", json=body)).json()

    async with _app(lambda r, j: add_kitchen_routes(r, KitchenService(st), AUTHED, j, 1000)) as c:
        await post(action="add", items=[{"name": "Milk"}], client_id="milk")
        await post(action="add", items=[{"name": "Bread"}], client_id="bread")  # was on the list before
        await post(action="cancel", client_id="milk")
        await post(action="cancel", client_id="bread")
        assert [i.id for i in st.shopping()] == [bread.id]
        await post(action="cancel", client_id="late")
        await post(action="add", items=[{"name": "Eggs"}], client_id="late")  # overtaken by its own cancel
        assert [i.id for i in st.shopping()] == [bread.id]


async def test_a_failed_todo_add_is_not_taken_for_done_and_can_be_cancelled(tmp_path, monkeypatch):
    store = TodoStore(tmp_path / "s.db")
    mine = store.add("Call the bank")
    async with _app(lambda r, j: add_todo_routes(r, store, AUTHED, j, 1000)) as c:
        for path in ("/todos", "/todos/quick"):
            body = {"text": f"via {path}", "client_id": path}
            with monkeypatch.context() as m:
                m.setattr(store, "add_checked", _full)
                assert (await c.post(path, json=body)).status_code == 500
            assert (await c.post(path, json=body)).json()["todo"]["text"] == f"via {path}"
        assert len(store.list("open")) == 3
        await c.post("/todos", json={"text": "Call the bank", "client_id": "bank"})
        for cid in ("bank", "todos", "never-seen"):
            assert (await c.delete(f"/todos/by-client/{cid}")).status_code == 200
        store.remember_client("x1", store.add("Water the plants").id, created=True)
        assert len((await c.delete("/todos/by-client/x1")).json()["items"]) == 3
        assert store.get(mine.id) is not None  # it was there before the phone's add
        late = (await c.post("/todos", json={"text": "Never mind", "client_id": "never-seen"})).json()
        assert late["duplicate"] is True and late["todo"] is None and len(store.list("open")) == 3


async def test_quick_todo_counts_tomorrow_from_when_it_was_typed(tmp_path):
    store = TodoStore(tmp_path / "s.db")
    typed = datetime.now() - timedelta(days=2)
    async with _app(lambda r, j: add_todo_routes(r, store, AUTHED, j, 1000)) as c:
        body = {"text": "buy milk tomorrow", "at": typed.timestamp()}
        out = (await c.post("/todos/quick", json=body)).json()
    assert out["todo"]["due"] == f"{typed + timedelta(days=1):%Y-%m-%d}"


@pytest.mark.parametrize("bad", [None, "x", True, 1e30, -1e30, 0])
def test_written_at_ignores_odd_times(bad):
    now = datetime(2026, 12, 11, 10)
    assert written_at(bad, now) == now
    assert written_at((now + timedelta(hours=1)).timestamp(), now) == now
    assert written_at((now - timedelta(hours=1)).timestamp(), now) == now - timedelta(hours=1)


def test_todo_ids_from_an_older_server_never_delete(tmp_path):
    db = sqlite3.connect(tmp_path / "s.db")
    db.execute(
        "CREATE TABLE todo_client_ids (key TEXT PRIMARY KEY, todo_id INTEGER NOT NULL, ts TEXT NOT NULL)"
    )
    db.execute("INSERT INTO todo_client_ids VALUES ('c', 1, '2999-01-01')")
    db.commit()
    db.close()
    store = TodoStore(tmp_path / "s.db")
    t = store.add("Pay the rent")
    assert t.id == 1 and store.client_todo("c") == 1
    assert store.cancel_client("c") is False and store.get(1) is not None  # nobody knows if that add made it


def test_notes_store_has_a_database_for_the_ids(tmp_path):
    """notes/feature.py reads it with getattr: a rename would silently forget ids at every restart."""
    assert NotesStore(tmp_path / "n.db").db is not None
