"""R11: replayed offline-queue writes (same client_id) are ignored within 24 h."""

import sqlite3
from typing import Annotated, Any

import httpx
from fastapi import APIRouter, Depends, FastAPI

from personal_claude_assistant.app_api.dedupe import TTL_S, ClientIds
from personal_claude_assistant.kitchen.api import add_kitchen_routes
from personal_claude_assistant.kitchen.service import KitchenService
from personal_claude_assistant.kitchen.store import KitchenStore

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
