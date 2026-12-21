"""Similar products (same family): one in stock stands in for the other in recipe coverage."""

from datetime import date
from pathlib import Path

import httpx
import pytest
from fakes import Clock
from fastapi import FastAPI

from personal_claude_assistant.app_api.api import app_api_router
from personal_claude_assistant.app_api.devices import DeviceStore
from personal_claude_assistant.channels.app_ch import AppChannel
from personal_claude_assistant.channels.app_log import AppLog
from personal_claude_assistant.kitchen.off import OpenFoodFacts
from personal_claude_assistant.kitchen.service import KitchenService
from personal_claude_assistant.kitchen.store import KitchenStore

TODAY = date(2026, 12, 10)
SUB = [{"want": "Sojasauce (dunkel)", "have": "helle Soja Sauce"}]


@pytest.fixture
def store(tmp_path: Path):
    s = KitchenStore(tmp_path / "kitchen.db", today=lambda: TODAY)
    s.stock_add("helle Soja Sauce", 500, "ml")
    s.recipe_add(
        "Ramen",
        [
            {"name": "Sojasauce (dunkel)", "qty": 10, "unit": "ml"},
            {"name": "Nudeln", "qty": 200, "unit": "g"},
        ],
    )
    yield s
    s.close()


def _ids(s: KitchenStore, *names: str) -> list[int]:
    return [s.find_product(n).id for n in names]  # type: ignore[union-attr]


def _link(s: KitchenStore, family: str = "Soja") -> None:
    s.set_family(_ids(s, "helle Soja Sauce", "Sojasauce (dunkel)"), family)


def test_no_family_means_missing(store: KitchenStore) -> None:
    c = store.coverage("Ramen")
    assert c.share == 0.0 and c.similar == []
    assert [m.name for m in c.missing] == ["Sojasauce (dunkel)", "Nudeln"]


def test_family_member_in_stock_covers_ingredient(store: KitchenStore) -> None:
    _link(store, "  Sojasauce ")
    assert store.find_product("helle Soja Sauce").family == "Sojasauce"  # type: ignore[union-attr]
    c = store.coverage("Ramen")
    assert c.share == 0.5
    assert [m.name for m in c.missing] == ["Nudeln"]
    assert c.similar == SUB
    assert c.json()["similar"] == SUB
    assert [p.name for p in store.similar_of(_ids(store, "Sojasauce (dunkel)")[0])] == ["helle Soja Sauce"]
    assert store.cookable()[0].similar == SUB  # ranked list uses the batched lookup


def test_own_stock_wins_and_partial_stock_tops_up(store: KitchenStore) -> None:
    _link(store)
    store.stock_add("Sojasauce (dunkel)", 20, "ml")
    assert store.coverage("Ramen").similar == []  # enough of the real thing
    r = store.recipe_add("Viel Soja", [{"name": "Sojasauce (dunkel)", "qty": 100, "unit": "ml"}])
    c = store.coverage(r.id)
    assert c.share == 1.0 and c.missing == []  # 20 of 100 ml, the light one fills the gap
    assert c.similar == SUB


def test_qtyless_ingredient_and_clear(store: KitchenStore) -> None:
    r = store.recipe_add("Dip", [{"name": "Sojasauce (dunkel)"}])
    _link(store)
    assert store.coverage(r.id).share == 1.0
    assert store.clear_families() == 2
    assert store.coverage(r.id).share == 0.0
    with pytest.raises(LookupError):
        store.set_family([9999], "x")


def test_staples_unchanged(store: KitchenStore) -> None:
    store.staples = ["Sojasauce (dunkel)"]
    _link(store)
    c = store.coverage("Ramen")
    assert c.staples == ["Sojasauce (dunkel)"] and c.similar == []


def test_cookable_text_shows_substitute(store: KitchenStore) -> None:
    _link(store)
    svc = KitchenService(store, OpenFoodFacts(httpx.MockTransport(lambda r: httpx.Response(404))))
    assert "≈ helle Soja Sauce instead of Sojasauce (dunkel)" in svc.cookable_text(store.cookable())


@pytest.fixture
def client(tmp_path, store):
    clock = Clock()
    log = AppLog(tmp_path / "app.db", keep_events=20, clock=clock)
    ch = AppChannel(log, "42", clock=clock)
    devices = DeviceStore(tmp_path / "app.db", clock=clock)
    code, _ = devices.new_code("42")
    token, _ = devices.redeem(code, "Phone")
    svc = KitchenService(store, OpenFoodFacts(httpx.MockTransport(lambda r: httpx.Response(404))))
    app = FastAPI()
    app.include_router(app_api_router(ch, devices, clock=clock, wall=clock, kitchen=svc))
    c = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")
    yield c, {"Authorization": f"Bearer {token}"}
    log.close()
    devices.close()


async def test_api_family_endpoint_and_recipe_coverage(client, store) -> None:
    c, auth = client
    ids = _ids(store, "helle Soja Sauce", "Sojasauce (dunkel)")
    r = await c.post("/api/v1/kitchen/products/family", json={"ids": ids, "family": "Soja"}, headers=auth)
    assert r.status_code == 200, r.text
    assert {p["family"] for p in r.json()["products"]} == {"Soja"}
    rid = store.resolve_recipe("Ramen").id
    cov = (await c.get(f"/api/v1/kitchen/recipes/{rid}", headers=auth)).json()["coverage"]
    assert cov["similar"] == SUB
    assert [m["name"] for m in cov["missing"]] == ["Nudeln"]
    r = await c.post("/api/v1/kitchen/products/family", json={"ids": ids, "family": None}, headers=auth)
    assert {p["family"] for p in r.json()["products"]} == {None}
    bad = await c.post("/api/v1/kitchen/products/family", json={"ids": ["x"]}, headers=auth)
    assert bad.status_code == 400
    gone = await c.post("/api/v1/kitchen/products/family", json={"ids": [9999], "family": "a"}, headers=auth)
    assert gone.status_code == 404
