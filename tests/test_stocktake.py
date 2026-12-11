"""Guided stock take: matching, set-not-add, not_seen kept, text without model, photos deleted, API, tool."""

import io
import json
from datetime import date

import httpx
import pytest
from fastapi import FastAPI
from PIL import Image

from personal_claude_assistant.app_api.api import app_api_router
from personal_claude_assistant.app_api.devices import DeviceStore
from personal_claude_assistant.channels.app_ch import AppChannel
from personal_claude_assistant.channels.app_log import AppLog
from personal_claude_assistant.kitchen.service import KitchenService
from personal_claude_assistant.kitchen.stocktake import StockTake, parse_text
from personal_claude_assistant.kitchen.store import KitchenStore
from personal_claude_assistant.kitchen.tools import kitchen_tools


@pytest.fixture
def store(tmp_path):
    s = KitchenStore(tmp_path / "kitchen.db", today=lambda: date(2026, 12, 10))
    s.stock_add("Milk", 1, "l", "fridge")
    s.stock_add("Butter", 250, "g", "fridge")
    s.stock_add("Eggs", 6, None, "storage")
    yield s
    s.close()


class FakeModel:
    def __init__(self, answer: str) -> None:
        self.answer, self.calls = answer, []

    async def __call__(self, prompt, images):
        self.calls.append((prompt, images))
        return self.answer


def png() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (8, 8), "white").save(buf, "PNG")
    return buf.getvalue()


def by_name(rows):
    return {r["name"]: r for r in rows}


async def test_images_match_existing_and_keep_not_seen(store, tmp_path):
    model = FakeModel(
        json.dumps(
            [
                {"name": "milk", "qty": 2, "unit": "l", "confidence": 0.9},
                {"name": "Milk 1,5%", "qty": 1, "unit": "l", "confidence": 0.8},
                {"name": "Yoghurt", "qty": 3, "unit": "pcs", "confidence": 0.4},
            ]
        )
    )
    tmp = tmp_path / "tmp"
    tmp.mkdir()
    rows = await StockTake(store, model, tmp).analyze_images("fridge", [png(), png()])
    r = by_name(rows)
    assert len(model.calls) == 1 and len(model.calls[0][1]) == 2  # one call, both photos
    assert list(tmp.iterdir()) == []  # photos deleted
    assert r["Milk"]["action"] == "update" and r["Milk"]["product_id"] is not None
    assert r["Milk"]["in_stock_qty"] == 1000 and r["Milk"]["seen_qty"] == 3  # merged, no duplicate row
    assert r["Yoghurt"]["action"] == "new" and r["Yoghurt"]["product_id"] is None
    assert r["Yoghurt"]["confidence"] == 0.4
    assert r["Butter"]["action"] == "not_seen" and "Eggs" not in r  # other location untouched
    assert len(rows) == 3


async def test_photos_deleted_on_failure(store, tmp_path):
    tmp = tmp_path / "tmp"
    tmp.mkdir()
    with pytest.raises(ValueError):
        await StockTake(store, FakeModel("[]"), tmp).analyze_images("fridge", [b"not an image"])
    assert list(tmp.iterdir()) == []


async def test_text_path_needs_no_model(store):
    rows = await StockTake(store, None).analyze_text("fridge", "milk, 2 yoghurts, butter")
    r = by_name(rows)
    assert r["Milk"]["action"] == "update" and r["Butter"]["action"] == "update"
    assert r["Yoghurts"]["action"] == "new" and r["Yoghurts"]["seen_qty"] == 2
    assert parse_text("I think there might be some stuff in the back of the shelf") is None
    with pytest.raises(ValueError):
        await StockTake(store, None).analyze_text(
            "fridge", "a long sentence about many different things here"
        )


async def test_text_falls_back_to_model(store):
    model = FakeModel('[{"name": "Butter", "qty": 1, "unit": "pcs", "confidence": 0.9}]')
    rows = await StockTake(store, model).analyze_text(
        "fridge", "there is some butter left at the back of the shelf"
    )
    assert len(model.calls) == 1 and by_name(rows)["Butter"]["action"] == "update"


def test_apply_sets_quantity_creates_and_removes_only_marked(store):
    stk = StockTake(store)
    milk = store.find_product("Milk")
    butter = store.find_product("Butter")
    summary = stk.apply(
        "fridge",
        [
            {"product_id": milk.id, "qty": 2, "unit": "l"},  # set, not 1 l + 2 l
            {"name": "Yoghurt", "qty": 3, "unit": "pcs", "category": "dairy"},
            {"product_id": butter.id, "qty": 0, "unit": "g", "remove": False},
        ],
    )
    assert summary == {"updated": 2, "created": 1, "removed": 0, "skipped": 0}
    fridge = {s.name: s for s in store.stock(location="fridge")}
    assert fridge["Milk"].qty == 2000
    assert fridge["Yoghurt"].qty == 3 and store.find_product("Yoghurt").category == "dairy"
    assert "Butter" not in fridge  # qty 0 set means none left
    assert store.stock(location="storage")[0].qty == 6  # other location untouched
    assert len(store.products()) == 4  # no duplicate products
    s2 = stk.apply("fridge", [{"product_id": milk.id, "remove": True}])
    assert s2["removed"] == 1 and "Milk" not in {s.name for s in store.stock(location="fridge")}


async def test_not_seen_kept_unless_remove(store):
    stk = StockTake(store)
    rows = await stk.analyze_text("fridge", "milk")
    nb = by_name(rows)["Butter"]
    assert nb["action"] == "not_seen"
    stk.apply("fridge", [{"product_id": 1, "qty": 1, "unit": "l"}])  # only the seen row sent
    assert "Butter" in {s.name for s in store.stock(location="fridge")}


def test_bad_location(store):
    with pytest.raises(ValueError):
        StockTake(store).apply("attic", [])


async def test_pantry_maps_to_storage(store):
    rows = await StockTake(store).analyze_text("pantry", "eggs")
    assert by_name(rows)["Eggs"]["action"] == "update"


@pytest.fixture
def api(tmp_path, store):
    clock = lambda: 1_000_000.0  # noqa: E731
    log = AppLog(tmp_path / "app.db", keep_events=20, clock=clock)
    ch = AppChannel(log, "42", clock=clock)
    devices = DeviceStore(tmp_path / "app.db", clock=clock)
    code, _ = devices.new_code("42")
    token, _ = devices.redeem(code, "Phone")
    svc = KitchenService(store)
    model = FakeModel('[{"name": "Milk", "qty": 1, "unit": "l", "confidence": 0.9}]')
    svc.importer = type("I", (), {"extract": model})()
    app = FastAPI()
    app.include_router(app_api_router(ch, devices, clock=clock, wall=clock, kitchen=svc))
    c = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")
    yield c, {"Authorization": f"Bearer {token}"}, svc, model
    log.close()
    devices.close()


async def test_api_analyze_and_apply(api):
    c, auth, svc, model = api
    r = await c.post(
        "/api/v1/kitchen/stocktake/analyze",
        headers=auth,
        data={"location": "fridge"},
        files=[("file", ("a.png", png(), "image/png"))],
    )
    assert r.status_code == 200 and {x["name"] for x in r.json()["rows"]} == {"Milk", "Butter"}
    r = await c.post(
        "/api/v1/kitchen/stocktake/analyze", headers=auth, data={"location": "fridge", "text": "eggs, jam"}
    )
    assert r.status_code == 200 and len(model.calls) == 1  # text parsed locally
    r = await c.post(
        "/api/v1/kitchen/stocktake/analyze", headers=auth, data={"location": "nowhere", "text": "x"}
    )
    assert r.status_code == 400
    r = await c.post(
        "/api/v1/kitchen/stocktake/apply",
        headers=auth,
        json={"location": "fridge", "rows": [{"name": "Jam", "qty": 2, "unit": "pcs"}]},
    )
    assert r.status_code == 200 and r.json()["summary"]["created"] == 1


async def test_tool_propose_then_apply(store):
    svc = KitchenService(store)
    t = {x.name: x.handler for x in kitchen_tools(svc)}

    async def text(args):
        return (await t["stock_take"](args))["content"][0]["text"]

    out = await text({"location": "fridge", "text": "milk, eggs, butter"})
    assert "Stock take (fridge)" in out and "rows=" in out
    rows = json.loads(out.split("rows=", 1)[1].split(" (drop", 1)[0])
    assert {r["name"] for r in rows} == {"Milk", "Eggs", "Butter"}
    done = await text({"location": "fridge", "rows": json.dumps(rows)})
    assert "applied" in done and len(store.products()) == 3


async def test_api_stock_carries_search_fields(api):
    c, auth, svc, _ = api
    p = svc.store.ensure_product("Oat Drink", brand="Acme", category="drinks")
    svc.store.update_product(p.id, aliases=["oat milk"])
    svc.store.stock_add("Oat Drink", 1, "pcs", "fridge")
    r = await c.get("/api/v1/kitchen/stock", headers=auth)
    item = next(i for i in r.json()["items"] if i["name"] == "Oat Drink")
    assert item["aliases"] == ["oat milk"] and item["brand"] == "Acme" and item["category"] == "drinks"
