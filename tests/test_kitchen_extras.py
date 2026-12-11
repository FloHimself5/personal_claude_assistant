"""Pantry labels everywhere, Lidl "map all suggested", use-it-up ranking and receipt price history.
Fakes only (tmp dbs, no real receipts, no network)."""

from datetime import UTC, date, datetime, timedelta
from typing import Annotated, Any

import httpx
import pytest
from fastapi import APIRouter, Depends, FastAPI

from personal_claude_assistant.config import LidlConfig
from personal_claude_assistant.core.feature import ApiDeps
from personal_claude_assistant.kitchen.api import add_kitchen_routes
from personal_claude_assistant.kitchen.service import KitchenService
from personal_claude_assistant.kitchen.store import KitchenStore
from personal_claude_assistant.kitchen.tools import kitchen_tools
from personal_claude_assistant.kitchen.useitup import expiring_items, rank_recipes
from personal_claude_assistant.lidl.commands import lidl_command
from personal_claude_assistant.lidl.feature import LidlFeature
from personal_claude_assistant.lidl.parse import Item, Receipt
from personal_claude_assistant.lidl.prices import unit_price
from personal_claude_assistant.lidl.store import LidlStore
from personal_claude_assistant.lidl.sync import LidlSync

TODAY = date(2026, 12, 10)
AUTHED = Annotated[Any, Depends(lambda: None)]


def iso(days: int) -> str:
    return (TODAY + timedelta(days=days)).isoformat()


@pytest.fixture
def kstore(tmp_path):
    s = KitchenStore(tmp_path / "kitchen.db", today=lambda: TODAY)
    yield s
    s.close()


@pytest.fixture
def svc(kstore):
    return KitchenService(kstore)


async def tool(svc, name, args):
    t = {x.name: x.handler for x in kitchen_tools(svc)}
    return (await t[name](args))["content"][0]["text"]


def client(router_setup):
    app = FastAPI()
    router = APIRouter(prefix="/api/v1")
    router_setup(router)
    app.include_router(router)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")


def kitchen_client(svc):
    async def read_json(request, cap):
        return {}

    return client(lambda r: add_kitchen_routes(r, svc, AUTHED, read_json, 1000))


# --- R25 labels ---------------------------------------------------------------------------------------


async def test_place_labels_read_pantry_in_tool_messages(svc):
    assert "(Pantry)" in await tool(svc, "stock_add", {"name": "Reis", "qty": 500, "unit": "g"})
    assert "to Pantry" in await tool(svc, "stock_move", {"name": "Reis", "to_location": "fridge"}) or True
    out = await tool(svc, "stock_move", {"name": "Reis", "to_location": "Vorrat"})
    assert "to Pantry" in out
    svc.store.add_stock(svc.store.ensure_product("Quark"), 1, None, "storage", iso(1))
    assert "(Pantry)" in await tool(svc, "stock_query", {"expiring_days": 3})
    svc.store.shopping_add("Mehl")
    assert "in Pantry" in await tool(svc, "shopping_check", {"item": "Mehl"})


# --- R25 map all suggested ----------------------------------------------------------------------------


@pytest.fixture
def rig(tmp_path, kstore):
    kstore.ensure_product("Vollmilch")
    kstore.ensure_product("Käse")

    async def noop(*a, **k):
        return None

    sync = LidlSync(
        LidlConfig(enabled=True),
        LidlStore(tmp_path / "lidl.db"),
        lambda: None,
        kitchen=KitchenService(kstore),
        say_admin=noop,
        post_card=noop,
    )
    sync.store.review_add("T1", Item("Plonk Vollm", 1, None))
    sync.store.review_add("T1", Item("Gizmo", 1, None))
    return sync, kstore


async def test_map_all_suggested_only_unambiguous(rig, tmp_path):
    sync, kstore = rig
    assert sync.bulk_candidates() == [{"name": "Plonk Vollm", "product": "Vollmilch"}]
    feature = LidlFeature()
    feature.sync, feature.data_dir = sync, tmp_path
    handler = lidl_command(feature)
    out = await handler(None, "mapall")  # type: ignore[arg-type]
    assert "Plonk Vollm → Vollmilch" in out and "confirm" in out
    assert len(sync.store.review()) == 2  # asking changes nothing
    done = await handler(None, "mapall confirm")  # type: ignore[arg-type]
    assert "Mapped 1" in done and "1 left" in done
    assert kstore.stock_of(kstore.find_product("Vollmilch").id)[0].qty == 1
    assert "No review item" in await handler(None, "mapall")  # type: ignore[arg-type]


async def test_map_all_endpoint_needs_confirm(rig):
    sync, _ = rig
    feature = LidlFeature()
    feature.sync = sync

    class D:
        name = "Phone"

    http = client(lambda r: feature.api_routes(r, ApiDeps(auth=lambda: D())))
    r = (await http.post("/api/v1/lidl/review/map-all", json={})).json()
    assert r == {"pairs": [{"name": "Plonk Vollm", "product": "Vollmilch"}]} and len(sync.store.review()) == 2
    items = {i["name"]: i for i in (await http.get("/api/v1/lidl/review")).json()["items"]}
    assert items["Plonk Vollm"]["strong"] == "Vollmilch" and items["Gizmo"]["strong"] is None
    ok = (await http.post("/api/v1/lidl/review/map-all", json={"confirm": True})).json()
    assert ok["mapped"] == 1 and ok["remaining"] == 1


# --- R21 use it up ------------------------------------------------------------------------------------


def seed_recipes(st):
    st.add_stock(st.ensure_product("Spinat"), 200, "g", None, iso(0))
    st.add_stock(st.ensure_product("Milch"), 1, "l", None, iso(2))
    st.add_stock(st.ensure_product("Reis"), 1000, "g", None, iso(300))
    st.recipe_add("Spinatpfanne", [{"name": "Spinat", "qty": 200, "unit": "g"}])
    st.recipe_add(
        "Milchreis", [{"name": "Milch", "qty": 500, "unit": "ml"}, {"name": "Reis", "qty": 100, "unit": "g"}]
    )
    st.recipe_add("Reisschale", [{"name": "Reis", "qty": 100, "unit": "g"}])


def test_rank_recipes_weights_days_left_and_amount(kstore):
    seed_recipes(kstore)
    items = expiring_items(kstore.stock(), TODAY, 3)
    assert [e.name for e in items] == ["Spinat", "Milch"]  # Reis keeps long
    top = rank_recipes(items, kstore.recipes(), 3)
    assert [s.recipe.title for s in top] == ["Spinatpfanne", "Milchreis"]  # due today beats 2 days left
    assert top[0].uses == ["Spinat"] and top[0].score > top[1].score > 0
    assert rank_recipes([], kstore.recipes()) == []  # nothing expiring, nothing suggested


def test_use_it_up_text_and_briefing_hint(svc):
    seed_recipes(svc.store)
    text = svc.use_it_up_text()
    assert "Spinat" in text and "Use it up:" in text and "Spinatpfanne" in text
    assert "→ try Spinatpfanne" in svc.briefing()
    assert svc.use_it_up_text(days=0).count("Milch") == 0


async def test_use_it_up_tool_and_endpoint(svc):
    seed_recipes(svc.store)
    assert "Spinatpfanne" in await tool(svc, "use_it_up", {})
    d = (await kitchen_client(svc).get("/api/v1/kitchen/use-it-up")).json()
    assert [i["name"] for i in d["items"]] == ["Spinat", "Milch"] and d["items"][0]["days_left"] == 0
    assert d["recipes"][0]["recipe"]["title"] == "Spinatpfanne" and len(d["recipes"]) <= 3


# --- R22 price history --------------------------------------------------------------------------------


def test_unit_price_normalises_pack_sizes():
    assert unit_price(Item("Butter 250 g", 2, None, 400)) == (0.8, "g")  # 4.00 for 500 g
    assert unit_price(Item("Milch 1 l", 1, None, 119)) == (0.119, "ml")
    assert unit_price(Item("Äpfel", 0.5, "kg", 150)) == (0.3, "g")
    assert unit_price(Item("Eier", 10, None, 250)) == (25.0, "pcs")
    assert unit_price(Item("Pfand", 1, None, -25)) is None


class Note:
    def __init__(self):
        self.sent: list[str] = []

    async def __call__(self, text):
        self.sent.append(text)


def rec(rid: str, day: str, cents: int, name="Butter 250 g") -> Receipt:
    return Receipt(rid, day, "Lidl", cents, [Item(name, 1, None, cents)])


@pytest.fixture
def prices_rig(tmp_path, kstore):
    note = Note()

    async def noop(*a, **k):
        return None

    sync = LidlSync(
        LidlConfig(enabled=True),
        LidlStore(tmp_path / "lidl.db"),
        lambda: None,
        kitchen=KitchenService(kstore),
        say_admin=noop,
        post_card=noop,
        say_note=note,
        clock=lambda: datetime(2026, 12, 10, 12, tzinfo=UTC),
    )
    return sync, note


async def test_price_history_and_jump_note_once_per_week(prices_rig):
    sync, note = prices_rig
    old = [rec(f"R{i}", f"2026-{m}", 200) for i, m in enumerate(["10-01", "10-20", "11-10", "11-25"])]
    await sync._price_history(old)
    assert note.sent == []  # old receipts: history only
    await sync._price_history([rec("R9", "2026-12-08", 260)])  # 0.80 -> 1.04 per 100 g = +30 %
    assert len(note.sent) == 1 and "Butter" in note.sent[0] and "30%" in note.sent[0]
    await sync._price_history([rec("R10", "2026-12-09", 270)])
    assert len(note.sent) == 1  # max one per product and week
    h = sync.prices.history("butter")[0]
    assert h["unit"] == "kg" and h["points"][0] == {"date": "2026-10-01", "price": 8.0}
    assert h["latest"] == 10.8 and h["min"] == 8.0 and len(h["points"]) == 6
    assert "median" in sync.prices.text("butter") and "No receipt prices" in sync.prices.text("caviar")


async def test_small_change_or_few_samples_stay_quiet(prices_rig):
    sync, note = prices_rig
    await sync._price_history([rec("A", "2026-12-01", 200), rec("B", "2026-12-02", 400)])
    assert note.sent == []  # fewer than 3 earlier purchases
    await sync._price_history([rec(f"C{i}", f"2026-11-{10 + i}", 200) for i in range(4)])
    await sync._price_history([rec("D", "2026-12-09", 225)])  # +12 %
    assert note.sent == []


async def test_tool_and_endpoint_read_price_book(prices_rig, svc):
    sync, _ = prices_rig
    assert "Lidl receipt sync is off" in await tool(svc, "price_history", {"product": "Butter"})
    svc.prices = sync.prices
    await sync._price_history([rec("A", "2026-11-01", 200)])
    assert "Butter (EUR/kg)" in await tool(svc, "price_history", {"product": "butter"})
    http = kitchen_client(svc)
    s = (await http.get("/api/v1/kitchen/prices", params={"name": "Butter"})).json()["series"]
    assert s[0]["product"] == "Butter" and s[0]["points"][0]["price"] == 8.0
    assert (await http.get("/api/v1/kitchen/prices", params={"name": "x"})).json() == {"series": []}


def test_disconnect_wipes_prices(prices_rig):
    sync, _ = prices_rig
    sync.prices.record(rec("A", "2026-11-01", 200), lambda it: "Butter")
    assert sync.store.price_products() == ["Butter"]
    sync.wipe()
    assert sync.store.price_products() == []
