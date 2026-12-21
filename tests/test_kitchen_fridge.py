"""Fridge "eat soon": default best-before, ate / used up / thrown (+ waste log, undo), chat removal of
several items, the brief section."""

from datetime import date, datetime
from pathlib import Path

import httpx
import pytest
from fakes import Clock
from fastapi import FastAPI

from personal_claude_assistant.app_api.api import app_api_router
from personal_claude_assistant.app_api.devices import DeviceStore
from personal_claude_assistant.channels.app_ch import AppChannel
from personal_claude_assistant.channels.app_log import AppLog
from personal_claude_assistant.kitchen.service import KitchenService
from personal_claude_assistant.kitchen.shelf_life import default_best_before, shelf_days
from personal_claude_assistant.kitchen.store import KitchenStore
from personal_claude_assistant.kitchen.tools import KITCHEN_PROMPT, kitchen_tools
from personal_claude_assistant.routines import brief_sections
from personal_claude_assistant.routines.brief_collectors import eat_soon

TODAY = date(2026, 3, 10)


@pytest.fixture
def store(tmp_path: Path):
    s = KitchenStore(tmp_path / "kitchen.db", today=lambda: TODAY)
    s.shelf_life = {}
    yield s
    s.close()


@pytest.fixture
def svc(store):
    return KitchenService(store, None)


def test_shelf_days_category_keyword_override():
    assert shelf_days("Whatever", "meat") == 3
    assert shelf_days("Skyr Natur", None) == 10
    assert shelf_days("Bergkäse", None) == 14
    assert shelf_days("Hackfleisch gemischt", None) == 1
    assert shelf_days("Eier", None) == 21
    assert shelf_days("Schraubenzieher", None) is None
    assert shelf_days("Skyr", None, {"skyr": 14}) == 14
    assert shelf_days("x", "Dairy", {"dairy": 5}) == 5
    assert default_best_before("Milch", None, TODAY) == "2026-03-15"


def test_default_best_before_only_fridge_and_never_overwrites(store):
    s = store.stock_add("Skyr", 1, None, "fridge")
    assert s.best_before == "2026-03-20"
    s = store.stock_add("Schinken", 1, None, "fridge", "2026-03-11")
    assert s.best_before == "2026-03-11"
    assert store.stock_add("Reis", 1, "kg", "storage").best_before is None
    assert store.stock_add("Dings", 1, None, "fridge").best_before is None  # no match: no guess
    store.shelf_life = None  # config off
    assert store.stock_add("Quark", 1, None, "fridge").best_before is None


def test_eat_soon_order_and_flags(store):
    store.stock_add("Schinken", 100, "g", "fridge", "2026-03-08")
    store.stock_add("Skyr", 2, None, "fridge", "2026-03-12")
    store.stock_add("Dings", 1, None, "fridge")
    store.stock_add("Reis", 1, "kg", "storage")
    rows = store.eat_soon()
    assert [r["product"] for r in rows] == ["Schinken", "Skyr", "Dings"]
    assert rows[0]["expired"] and rows[0]["days_left"] == -2
    assert rows[1]["days_left"] == 2 and not rows[1]["expired"]
    assert rows[2]["days_left"] is None


def test_stock_actions_and_waste_and_undo(store):
    eggs = store.stock_add("Eier", 6, None, "fridge")
    ham = store.stock_add("Schinken", 200, "g", "fridge")
    skyr = store.stock_add("Skyr", 500, "g", "fridge")
    assert store.stock_action(eggs.id, "ate")["left"] == 5
    assert store.stock_action(ham.id, "ate")["qty"] == 150  # one portion
    assert store.stock_action(skyr.id, "ate", 100)["left"] == 400
    done = store.stock_action(ham.id, "thrown")
    assert done["qty"] == 50 and done["waste_id"]
    assert [w["product"] for w in store.waste()] == ["Schinken"]
    store.stock_undo(done)
    assert store.waste() == [] and store.total(ham.product_id, "g") == 50
    store.stock_action(skyr.id, "used_up")
    assert store.total(skyr.product_id, "g") == 0
    with pytest.raises(LookupError):
        store.stock_action(skyr.id, "ate")
    with pytest.raises(ValueError):
        store.stock_action(eggs.id, "eaten")


async def test_chat_remove_several_items(svc):
    st = svc.store
    st.stock_add("Eier", 6, None, "fridge")
    st.stock_add("Skyr Natur", 2, None, "fridge")
    st.stock_add("Schinken", 200, "g", "fridge")
    t = {x.name: x.handler for x in kitchen_tools(svc)}

    async def text(args: dict) -> str:
        return (await t["stock_remove"](args))["content"][0]["text"]

    out = await text({"items": [{"name": "Eier", "qty": 2}, {"name": "Skyr"}, {"name": "Butter"}]})
    assert "2 Stk Eier; 4 Stk left" in out and "1 Stk Skyr Natur; 1 Stk left" in out
    assert "Not in stock: Butter" in out
    out = await text({"items": [{"name": "Schinken", "how": "thrown"}]})
    assert "thrown away" in out and "none left" in out
    assert st.waste()[0]["qty"] == 200
    assert "Removed 4 Stk Eier" in await text({"name": "Eier"})  # one name, no qty: used up
    assert "stock_remove" in KITCHEN_PROMPT and "weggeworfen" in KITCHEN_PROMPT


async def test_api_fridge(tmp_path, svc):
    clock = Clock()
    log = AppLog(tmp_path / "app.db", keep_events=20, clock=clock)
    ch = AppChannel(log, "42", clock=clock)
    devices = DeviceStore(tmp_path / "app.db", clock=clock)
    code, _ = devices.new_code("42")
    token, _ = devices.redeem(code, "Phone")
    auth = {"Authorization": f"Bearer {token}"}
    app = FastAPI()
    app.include_router(app_api_router(ch, devices, clock=clock, wall=clock, kitchen=svc))
    svc.store.stock_add("Skyr", 2, None, "fridge")
    k = "/api/v1/kitchen"
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        items = (await c.get(f"{k}/fridge", headers=auth)).json()["items"]
        assert items[0]["product"] == "Skyr" and items[0]["days_left"] == 10
        r = (
            await c.post(f"{k}/fridge", headers=auth, json={"action": "thrown", "id": items[0]["id"]})
        ).json()
        assert r["items"] == [] and r["done"]["waste_id"]
        assert (await c.get(f"{k}/waste", headers=auth)).json()["items"][0]["product"] == "Skyr"
        r = (await c.post(f"{k}/fridge", headers=auth, json={"action": "undo", "done": r["done"]})).json()
        assert r["items"][0]["qty"] == 2
        assert (await c.get(f"{k}/waste", headers=auth)).json()["items"] == []
        bad = await c.post(f"{k}/fridge", headers=auth, json={"action": "ate", "id": 999})
        assert bad.status_code == 404
    log.close()
    devices.close()


async def test_brief_eat_soon_section(svc):
    svc.store.stock_add("Schinken", 1, None, "fridge", "2026-03-09")
    svc.store.stock_add("Skyr", 1, None, "fridge", "2026-03-11")
    svc.store.stock_add("Eier", 1, None, "fridge")  # 21 days: not soon
    assert svc.eat_soon_line() == "Schinken (expired), Skyr (tomorrow)"

    class Ctx:
        extra = {"kitchen": svc}

    lines = await eat_soon(Ctx(), "briefing")  # type: ignore[arg-type]
    assert lines == ["Schinken (expired), Skyr (tomorrow)"]
    assert await eat_soon(type("C", (), {"extra": {}})(), "briefing") is None  # type: ignore[arg-type]
    now = datetime(2026, 3, 10, 7, 0)  # a Tuesday
    secs = brief_sections.build({"eat_soon": lines}, now)
    assert [s.key for s in secs] == ["eatsoon"] and secs[0].title == "Eat soon"
    off = brief_sections.resolve_switches(None, {"eatsoon": False})
    assert brief_sections.build({"eat_soon": lines}, now, switches=off) == []
