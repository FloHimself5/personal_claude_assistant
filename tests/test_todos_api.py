"""App todo routes (GET/POST/PATCH/DELETE /todos) and POST /messages/send."""

import httpx
import pytest
from fastapi import FastAPI

from personal_claude_assistant.app_api.api import app_api_router
from personal_claude_assistant.app_api.devices import DeviceStore
from personal_claude_assistant.channels.app_ch import AppChannel
from personal_claude_assistant.channels.app_log import AppLog
from personal_claude_assistant.messages.service import MessageService
from personal_claude_assistant.messages.store import MessageStore
from personal_claude_assistant.todos.store import TodoStore


@pytest.fixture
def parts(tmp_path):
    log = AppLog(tmp_path / "app.db", keep_events=20)
    ch = AppChannel(log, "42")
    devices = DeviceStore(tmp_path / "app.db")
    code, _ = devices.new_code("42")
    token, _ = devices.redeem(code, "Pixel")
    yield ch, devices, {"Authorization": f"Bearer {token}"}
    log.close()
    devices.close()


def client(parts, **kw) -> httpx.AsyncClient:
    ch, devices, _ = parts
    app = FastAPI()
    app.include_router(app_api_router(ch, devices, **kw))
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")


async def test_todos_crud(parts, tmp_path):
    store = TodoStore(tmp_path / "state.db")
    auth = parts[2]
    async with client(parts, todos=store) as c:
        assert (await c.get("/api/v1/todos")).status_code == 401
        assert (await c.get("/api/v1/status", headers=auth)).json()["features"]["todos"] is True
        r = await c.post("/api/v1/todos", headers=auth, json={"text": "Call the bank", "due": "2020-01-01"})
        assert r.status_code == 200
        todo = r.json()["todo"]
        assert todo["overdue"] and not todo["done"]
        assert (await c.post("/api/v1/todos", headers=auth, json={"text": " "})).status_code == 400
        assert (
            await c.post("/api/v1/todos", headers=auth, json={"text": "x", "due": "soon"})
        ).status_code == 400
        await c.post("/api/v1/todos", headers=auth, json={"text": "Water plants"})
        items = (await c.get("/api/v1/todos", headers=auth)).json()
        assert [i["text"] for i in items["items"]] == ["Call the bank", "Water plants"] and items["open"] == 2
        r = await c.patch(f"/api/v1/todos/{todo['id']}", headers=auth, json={"done": True})
        assert r.json()["todo"]["done"] and r.json()["open"] == 1
        done = (await c.get("/api/v1/todos?status=done", headers=auth)).json()["items"]
        assert [i["id"] for i in done] == [todo["id"]]
        r = await c.patch(f"/api/v1/todos/{todo['id']}", headers=auth, json={"done": False, "due": None})
        assert r.json()["todo"]["due"] is None
        assert (await c.patch("/api/v1/todos/999", headers=auth, json={"done": True})).status_code == 404
        assert (
            await c.patch(f"/api/v1/todos/{todo['id']}", headers=auth, json={"done": "x"})
        ).status_code == 400
        assert (await c.get("/api/v1/todos?status=bad", headers=auth)).status_code == 400
        r = await c.delete(f"/api/v1/todos/{todo['id']}", headers=auth)
        assert r.json()["open"] == 1
        assert (await c.delete(f"/api/v1/todos/{todo['id']}", headers=auth)).status_code == 404
    store.close()


async def test_todos_off_without_store(parts):
    async with client(parts) as c:
        assert (await c.get("/api/v1/todos", headers=parts[2])).status_code == 404


async def test_messages_send_and_latest(parts, tmp_path):
    db = tmp_path / "shared" / "messages" / "messages.db"
    members = {"alice": "Alice", "bob": "Robert"}

    async def post(*a, **kw):
        return ["1"]

    a = MessageService(MessageStore(db), "alice", members, post)
    auth = parts[2]
    async with client(parts, messages=a) as c:
        assert (await c.post("/api/v1/messages/send", headers=auth, json={"text": " "})).status_code == 400
        r = await c.post("/api/v1/messages/send", headers=auth, json={"text": "Dinner at 7?"})
        assert (
            r.status_code == 200 and r.json()["to"] == "Robert" and r.json()["message"] == "Sent to Robert."
        )
        r = await c.post("/api/v1/messages/send", headers=auth, json={"text": "hi", "to": "nobody"})
        assert r.status_code == 404
        latest = (await c.get("/api/v1/messages/latest", headers=auth)).json()
        assert latest["message"] is None and latest["to"] == ["Robert"]
        assert latest["sent"]["person"] == "Robert" and latest["sent"]["text"] == "Dinner at 7?"
    async with client(parts) as c:
        r = await c.post("/api/v1/messages/send", headers=auth, json={"text": "hi"})
        assert r.status_code == 404
    a.store.close()


async def test_todo_add_client_id_dedupes(parts, tmp_path):
    store = TodoStore(tmp_path / "state.db")
    auth = parts[2]
    async with client(parts, todos=store) as c:
        for path, body in (("/todos", {"text": "aaa"}), ("/todos/quick", {"text": "bbb tomorrow"})):
            body = {**body, "client_id": "td-" + path}
            first = (await c.post(f"/api/v1{path}", json=body, headers=auth)).json()
            again = (await c.post(f"/api/v1{path}", json=body, headers=auth)).json()
            assert "duplicate" not in first and again["duplicate"] is True
            assert again["todo"]["id"] == first["todo"]["id"]
        assert len(store.list("open")) == 2
        await c.post("/api/v1/todos", json={"text": "ccc"}, headers=auth)
        await c.post("/api/v1/todos", json={"text": "ccc"}, headers=auth)
        assert len(store.list("open")) == 3  # the same text twice is one todo
