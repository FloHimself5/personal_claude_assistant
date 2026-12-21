"""GET /kitchen/recipes: A-Z list with cookable share, ingredient names and aliases; q matches ingredients."""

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


@pytest.fixture
def store(tmp_path: Path):
    s = KitchenStore(tmp_path / "kitchen.db", today=lambda: TODAY)
    s.recipe_add(
        "zucchini-Pfanne", [{"name": "Zucchini", "qty": 2}, {"name": "Reis", "qty": 200, "unit": "g"}]
    )
    s.recipe_add("Apfelkuchen", [{"name": "Äpfel", "qty": 4}, {"name": "Mehl", "qty": 200, "unit": "g"}])
    s.recipe_add("bratkartoffeln", [{"name": "Kartoffeln", "qty": 500, "unit": "g"}])
    s.stock_add("Mehl", 200, "g")
    s.stock_add("Äpfel", 2)
    s.update_product(s.find_product("Zucchini").id, aliases=["Courgette"])  # type: ignore[union-attr]
    yield s
    s.close()


def test_recipe_find_matches_ingredient_alias(store):
    assert [r.title for r in store.recipe_find("courgette")] == ["zucchini-Pfanne"]
    assert [r.title for r in store.recipe_find("mehl")] == ["Apfelkuchen"]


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


async def test_recipes_sorted_with_share_and_ingredients(client):
    c, auth = client
    async with c:
        rows = (await c.get("/api/v1/kitchen/recipes", headers=auth)).json()["recipes"]
        assert [r["title"] for r in rows] == ["Apfelkuchen", "bratkartoffeln", "zucchini-Pfanne"]
        apfel, kartoffel, zucchini = rows
        assert apfel["share"] == 0.75  # apples 2/4 + flour 200/200
        assert kartoffel["share"] == 0.0
        assert apfel["ingredients"] == ["Äpfel", "Mehl"] and "servings" in apfel and "steps" not in apfel
        assert zucchini["aliases"] == ["Courgette"]
        hits = (await c.get("/api/v1/kitchen/recipes?q=courgette", headers=auth)).json()["recipes"]
        assert [r["title"] for r in hits] == ["zucchini-Pfanne"]
        hits = (await c.get("/api/v1/kitchen/recipes?q=APFEL", headers=auth)).json()["recipes"]
        assert [r["title"] for r in hits] == ["Apfelkuchen"]
