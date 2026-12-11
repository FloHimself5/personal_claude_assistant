"""Kitchen: units, product matching, stock/shopping/recipes logic, Open Food Facts (MockTransport), purchases,
/shop /stock /cook, tools, /api/v1/kitchen, briefing line, slash commands. No network."""

import json
from datetime import date
from pathlib import Path
from typing import Any

import httpx
import pytest
from fakes import Clock
from fastapi import FastAPI

from personal_claude_assistant.app_api.api import app_api_router
from personal_claude_assistant.app_api.devices import DeviceStore
from personal_claude_assistant.channels.app_ch import AppChannel
from personal_claude_assistant.channels.app_log import AppLog
from personal_claude_assistant.channels.discord_commands import build_commands
from personal_claude_assistant.config import Settings
from personal_claude_assistant.kitchen.commands import cook_command, run_shop, stock_command
from personal_claude_assistant.kitchen.off import (
    USER_AGENT,
    LookupFailed,
    OpenFoodFacts,
    category_from_tags,
    parse_pack,
)
from personal_claude_assistant.kitchen.service import KitchenService
from personal_claude_assistant.kitchen.store import KitchenStore, norm_location
from personal_claude_assistant.kitchen.tools import KITCHEN_PROMPT, create_kitchen_server, kitchen_tools
from personal_claude_assistant.kitchen.units import convert, fmt_qty, name_key, normalize, parse_item, stem
from personal_claude_assistant.routines import collectors

TODAY = date(2026, 12, 10)
EAN = "4000000000017"


@pytest.fixture
def store(tmp_path: Path):
    s = KitchenStore(tmp_path / "kitchen.db", today=lambda: TODAY)
    yield s
    s.close()


def off_transport(calls: list[httpx.Request], status: int = 200, body: Any = None) -> httpx.MockTransport:
    def handler(req: httpx.Request) -> httpx.Response:
        calls.append(req)
        if body is None:
            return httpx.Response(
                status,
                json={
                    "status": 1,
                    "product": {
                        "product_name": "Whole milk",
                        "product_name_de": "Vollmilch",
                        "brands": "Hof, Other",
                        "quantity": "1 l",
                        "categories_tags": ["en:dairies", "en:milks"],
                    },
                },
            )
        return httpx.Response(status, json=body)

    return httpx.MockTransport(handler)


@pytest.fixture
def svc(store):
    calls: list[httpx.Request] = []
    s = KitchenService(store, OpenFoodFacts(off_transport(calls)), expiring_days=2)
    s.calls = calls  # type: ignore[attr-defined]
    return s


# --- units + names --------------------------------------------------------------------------------


def test_units():
    assert normalize(2, "kg") == (2000, "g")
    assert normalize(1.5, "L") == (1500, "ml")
    assert normalize(2, "EL") == (30, "ml") and normalize(1, "TL") == (5, "ml")
    assert normalize(3, "Stk") == (3, "pcs") and normalize(3, None) == (3, "pcs")
    assert normalize(2, "Dose") == (2, "dose")
    assert convert(500, "g", "kg") == 0.5 and convert(1, "l", "g") is None
    assert fmt_qty(1500, "g") == "1.5 kg" and fmt_qty(3, "pcs") == "3 Stk" and fmt_qty(250, "ml") == "250 ml"


def test_parse_item():
    assert parse_item("2 l Milch") == ("Milch", 2, "l")
    assert parse_item("500g Reis") == ("Reis", 500, "g")
    assert parse_item("6 Eier") == ("Eier", 6, None)
    assert parse_item("1,5 kg Mehl") == ("Mehl", 1.5, "kg")
    assert parse_item("Eier") == ("Eier", None, None)


def test_name_matching_helpers():
    assert name_key("Äpfel ") == "aepfel" and name_key("Käse-Spätzle") == "kaese spaetzle"
    assert stem("tomaten") == stem("tomate") and stem("eier") == "ei" and stem("eggs") == "egg"


def test_product_match_case_umlaut_plural_alias_barcode(store):
    p = store.ensure_product("Tomate")
    assert store.find_product("TOMATEN").id == p.id
    k = store.ensure_product("Käse")
    assert store.find_product("kaese").id == k.id
    store.update_product(k.id, aliases=["Gouda"], barcode=EAN)
    assert store.find_product("gouda").id == k.id
    assert store.find_product(barcode=EAN).id == k.id
    assert store.find_product("Banane") is None
    assert store.ensure_product("tomaten").id == p.id  # no duplicate


def test_migrations_idempotent(tmp_path):
    path = tmp_path / "k.db"
    a = KitchenStore(path)
    a.stock_add("Reis", 1, "kg")
    a.close()
    b = KitchenStore(path)  # schema + ALTERs run again without error, data kept
    assert b.stock()[0].qty == 1000
    b.close()


def test_norm_location():
    assert norm_location("Kühlschrank") == "fridge" and norm_location("TK") == "freezer"
    assert norm_location("Keller") == "keller" and norm_location("") is None


# --- stock + shopping -----------------------------------------------------------------------------


def test_stock_add_remove_set(store):
    store.stock_add("Reis", 1, "kg", "storage")
    store.stock_add("Reis", 500, "g", "storage")
    assert [(s.qty, s.unit) for s in store.stock()] == [(1500, "g")]
    p, took, unit = store.stock_remove("reis", 0.2, "kg")
    assert (took, unit) == (200, "g") and store.total(p.id, "g") == 1300
    with pytest.raises(ValueError):
        store.stock_remove("Reis", 1, "l")
    store.stock_set("Reis", 2, "kg", "storage")
    assert store.total(p.id, "g") == 2000
    store.stock_remove("Reis")
    assert store.stock() == []
    with pytest.raises(LookupError):
        store.stock_remove("Reis")


def test_remove_takes_soonest_best_before_first(store):
    store.stock_add("Joghurt", 2, "Stk", "fridge", "2026-12-20")
    store.stock_add("Joghurt", 2, "Stk", "fridge", "2026-12-11")
    store.stock_remove("Joghurt", 3)
    left = store.stock()
    assert [(s.qty, s.best_before) for s in left] == [(1, "2026-12-20")]


def test_location_default_by_category(store):
    assert store.stock_add("Milch", 1, "l", category="dairy").location == "fridge"
    assert store.stock_add("Erbsen", 500, "g", category="frozen").location == "freezer"
    assert store.stock_add("Nudeln", 500, "g").location == "storage"


def test_below_min_goes_on_shopping_list_once(store):
    store.stock_add("Milch", 2, "l")
    store.set_min("Milch", 1, "l")
    assert store.shopping() == []
    store.stock_remove("Milch", 1.5, "l")
    items = store.shopping()
    assert len(items) == 1 and items[0].added_by == "auto" and items[0].qty == 500 and items[0].unit == "ml"
    store.stock_remove("Milch", 0.2, "l")
    assert len(store.shopping()) == 1  # no duplicate


def test_shopping_add_merge_check_into_stock(store):
    store.ensure_product("Milch", "l", category="dairy")
    store.shopping_add("Milch", 1, "l")
    store.shopping_add("milch", 500, "ml")
    store.shopping_add("Eier", 6)
    items = store.shopping()
    assert [(i.text, i.qty, i.unit) for i in items] == [("Milch", 1500, "ml"), ("Eier", 6, "pcs")]
    item, stock = store.shopping_check("Milch")
    assert item.checked and stock and stock.location == "fridge" and stock.qty == 1500
    _, eggs = store.shopping_check(f"#{items[1].id}", location="Kühlschrank")
    assert eggs and eggs.location == "fridge" and eggs.qty == 6 and eggs.name == "Eier"
    assert store.shopping() == []
    with pytest.raises(LookupError):
        store.shopping_check("Butter")


def test_expiring(store):
    store.stock_add("Hack", 500, "g", "fridge", "2026-12-11")
    store.stock_add("Reis", 1, "kg", "storage", "2027-06-01")
    store.stock_add("Sahne", 1, "Stk", "fridge", "2026-12-09")
    assert [s.name for s in store.expiring(2)] == ["Sahne", "Hack"]


# --- recipes --------------------------------------------------------------------------------------


def add_recipes(store):
    store.recipe_add(
        "Pasta Tomate",
        [
            {"name": "Nudeln", "qty": 250, "unit": "g"},
            {"name": "Tomaten", "qty": 4},
            {"name": "Basilikum", "optional": True},
        ],
        ["Nudeln kochen", "Soße"],
        servings=2,
        tags=["schnell"],
    )
    store.recipe_add(
        "Omelett", [{"name": "Eier", "qty": 3}, {"name": "Milch", "qty": 50, "unit": "ml"}], servings=1
    )


def test_recipe_add_find(store):
    add_recipes(store)
    assert [r.title for r in store.recipe_find("tomate")] == ["Pasta Tomate"]
    assert [r.title for r in store.recipe_find("schnell")] == ["Pasta Tomate"]
    assert [r.title for r in store.recipe_find("ei")] == ["Omelett"]
    r = store.resolve_recipe("pasta")
    assert r.steps == ["Nudeln kochen", "Soße"] and r.ingredients[2].optional
    with pytest.raises(ValueError):
        store.recipe_add("Leer", [])


def test_cookable_ranking_scaling_and_missing(store):
    add_recipes(store)
    store.stock_add("Nudeln", 500, "g")
    store.stock_add("Tomaten", 2)
    store.stock_add("Eier", 6)
    store.stock_add("Milch", 1, "l")
    ranked = store.cookable()
    assert [c.recipe.title for c in ranked] == ["Omelett", "Pasta Tomate"]
    pasta = ranked[1]
    assert pasta.share == pytest.approx(0.75)  # Nudeln 1.0, Tomaten 0.5; optional ignored
    assert [(m.name, m.qty) for m in pasta.missing] == [("Tomaten", 2)]
    scaled = store.coverage("Omelett", servings=3)  # 9 eggs needed, 6 there
    assert scaled.share == pytest.approx((6 / 9 + 1) / 2) and scaled.missing[0].qty == 3


def test_cookable_prefers_expiring(store):
    store.recipe_add("A", [{"name": "Reis", "qty": 100, "unit": "g"}])
    store.recipe_add("B", [{"name": "Hack", "qty": 100, "unit": "g"}])
    store.stock_add("Reis", 1, "kg")
    store.stock_add("Hack", 500, "g", "fridge", "2026-12-12")
    ranked = store.cookable()
    assert ranked[0].recipe.title == "B" and ranked[0].expiring == ["Hack"] and ranked[0].score > 1


def test_cooked_subtracts_and_logs(store):
    add_recipes(store)
    store.stock_add("Eier", 6)
    store.stock_add("Milch", 1, "l")
    store.set_min("Eier", 4)
    r, used = store.cooked("Omelett", servings=1)
    assert ("Eier", 3, "pcs") in used and r.last_cooked == "2026-12-10"
    assert store.total(store.find_product("Eier").id, "pcs") == 3
    assert store.cook_log()[0]["title"] == "Omelett"
    assert [i.text for i in store.shopping()] == ["Eier"]  # dropped below min


def test_shop_missing(store):
    add_recipes(store)
    added = store.shop_missing("Pasta Tomate")
    assert {(i.text, i.added_by) for i in added} == {("Nudeln", "recipe"), ("Tomaten", "recipe")}


# --- Open Food Facts + purchases ------------------------------------------------------------------


def test_off_helpers():
    assert (
        parse_pack("1,5 l") == (1.5, "l")
        and parse_pack("6 x 125 g") == (125, "g")
        and parse_pack("")
        == (
            None,
            None,
        )
    )
    assert category_from_tags(["en:frozen-foods", "en:dairies"]) == "frozen"
    assert category_from_tags(["en:snacks"]) is None


async def test_barcode_lookup_caches(svc):
    res = await svc.barcode_lookup(EAN)
    assert res["found"] and res["source"] == "openfoodfacts"
    p = res["product"]
    assert (p["name"], p["brand"], p["category"], p["pack_qty"], p["pack_unit"]) == (
        "Vollmilch",
        "Hof",
        "dairy",
        1.0,
        "l",
    )
    req = svc.calls[0]
    assert req.headers["user-agent"] == USER_AGENT and "@" not in USER_AGENT
    assert req.url.path == f"/api/v2/product/{EAN}.json" and "product_name_de" in req.url.params["fields"]
    again = await svc.barcode_lookup(EAN)
    assert again["source"] == "local" and len(svc.calls) == 1
    with pytest.raises(ValueError):
        await svc.barcode_lookup("12ab")


async def test_off_not_found_and_errors():
    calls: list[httpx.Request] = []
    off = OpenFoodFacts(off_transport(calls, body={"status": 0}))
    assert await off.lookup(EAN) is None
    assert await OpenFoodFacts(off_transport(calls, status=404, body={})).lookup(EAN) is None
    with pytest.raises(LookupFailed):
        await OpenFoodFacts(off_transport(calls, status=500, body={})).lookup(EAN)

    def boom(req):
        raise httpx.ConnectError("down")

    with pytest.raises(LookupFailed):
        await OpenFoodFacts(httpx.MockTransport(boom)).lookup(EAN)


async def test_purchases_batch(svc):
    st = svc.store
    st.shopping_add("Vollmilch")
    st.shopping_add("Brot")
    res = await svc.purchases_add(
        [
            {"barcode": EAN, "qty": 2},  # OFF: Vollmilch 1 l, dairy → 2 packs in the fridge
            {"name": "Brot"},
            {"name": "Erbsen", "qty": 450, "unit": "g", "location": "freezer"},
        ]
    )
    assert res["unknown"] == [] and set(res["checked_off"]) == {"Vollmilch", "Brot"}
    milk = next(a for a in res["added"] if a["name"] == "Vollmilch")
    assert milk["location"] == "fridge" and milk["stock"]["qty"] == 2000 and milk["stock"]["unit"] == "ml"
    assert st.shopping() == []
    # unknown barcode without name (OFF knows nothing) → reported; with name → remembered
    svc.off = OpenFoodFacts(off_transport([], body={"status": 0}))
    res = await svc.purchases_add([{"barcode": "4000000000024"}])
    assert res["unknown"] == ["4000000000024"] and "need a name" in res["text"]
    await svc.purchases_add([{"barcode": "4000000000024", "name": "Hafermilch", "qty": 1, "unit": "l"}])
    assert st.find_product(barcode="4000000000024").name == "Hafermilch"
    with pytest.raises(ValueError):
        await svc.purchases_add([])


def test_briefing_line(svc):
    assert svc.briefing() is None
    svc.store.stock_add("Hack", 500, "g", "fridge", "2026-12-11")
    svc.store.stock_add("Reis", 1, "kg", "storage", "2026-12-30")
    assert svc.briefing() == "🥫 Use soon: Hack (tomorrow)"


async def test_briefing_collector(svc):
    assert "kitchen" in collectors.KINDS["briefing"]
    svc.store.stock_add("Sahne", 1, "Stk", "fridge", "2026-12-10")
    ctx = type("Ctx", (), {"extra": {"kitchen": svc}})()
    assert await collectors.REGISTRY["kitchen"](ctx, "briefing") == "🥫 Use soon: Sahne (today)"
    assert await collectors.REGISTRY["kitchen"](type("Ctx", (), {"extra": {}})(), "briefing") is None


def test_config_defaults():
    s = Settings()
    assert s.kitchen.enabled is False and s.kitchen.expiring_days == 2
    assert (
        Settings.model_validate({"kitchen": {"enabled": True, "expiring_days": 3}}).kitchen.expiring_days == 3
    )


# --- commands -------------------------------------------------------------------------------------


async def test_shop_command(svc):
    assert run_shop(svc, "") == "Shopping list is empty."
    out = run_shop(svc, "add 2 l Milch, Eier, 500g Reis")
    assert "Milch — 2 l" in out and "Eier" in out and "Reis — 500 g" in out
    listing = run_shop(svc, "")
    assert listing.startswith("Shopping list:") and listing.count("•") == 3
    assert run_shop(svc, "done milch, Eier").startswith("Bought: Milch → storage, Eier → storage")
    assert "No such" not in run_shop(svc, "remove Reis") and run_shop(svc, "") == "Shopping list is empty."
    assert "not on the shopping list" in run_shop(svc, "done Butter")
    assert run_shop(svc, "frobnicate").startswith("Usage")


async def test_stock_and_cook_commands(svc):
    st = svc.store
    st.stock_add("Milch", 1, "l", "fridge", "2026-12-11")
    st.stock_add("Reis", 1, "kg", "storage")
    stock = stock_command(svc)
    all_ = await stock(None, "")
    assert "**Fridge**" in all_ and "Milch 1 l · bb 2026-12-11 (tomorrow)" in all_ and "Reis 1 kg" in all_
    fridge = await stock(None, "kühlschrank")
    assert "Reis" not in fridge and "Milch" in fridge
    assert "Reis" in await stock(None, "reis") and "Nothing in stock" in await stock(None, "Butter")
    cook = cook_command(svc)
    assert "No recipes yet" in await cook(None, "")
    st.recipe_add(
        "Milchreis",
        [
            {"name": "Reis", "qty": 125, "unit": "g"},
            {"name": "Milch", "qty": 1, "unit": "l"},
            {"name": "Zucker", "qty": 2, "unit": "EL"},
        ],
    )
    out = await cook(None, "")
    assert "Milchreis" in out and "67%" in out and "missing: Zucker 30 ml" in out and "use up: Milch" in out


# --- tools ----------------------------------------------------------------------------------------


async def test_tools(svc):
    _, names = create_kitchen_server(svc)
    assert len(names) == 17 and "mcp__kitchen__purchases_add" in names
    assert "confirm" in KITCHEN_PROMPT and "purchases_add" in KITCHEN_PROMPT
    desc = {x.name: x.description for x in kitchen_tools(svc)}
    assert "Pfand" in desc["purchases_add"] and "confirm" in desc["purchases_add"]
    t = {x.name: x.handler for x in kitchen_tools(svc)}

    async def text(name: str, args: dict) -> str:
        return (await t[name](args))["content"][0]["text"]

    assert "Added: Milch 1 l" in await text(
        "stock_add", {"name": "Milch", "qty": 1, "unit": "l", "min_qty": 0.5}
    )
    assert "Removed 800 ml Milch; 200 ml left" in await text(
        "stock_remove", {"name": "Milch", "qty": 0.8, "unit": "l"}
    )
    assert "Milch" in await text("shopping_list", {})  # auto: below min
    assert "Eier" in await text("shopping_add", {"items": [{"name": "Eier", "qty": 10}]})
    assert "Bought Eier" in await text("shopping_check", {"item": "eier"})
    saved = await text(
        "recipe_add",
        {"title": "Rührei", "servings": 1, "ingredients": [{"name": "Eier", "qty": 2}], "steps": ["Braten"]},
    )
    assert saved.startswith("Saved recipe #1 Rührei")
    assert "Rührei" in await text("recipe_find", {"query": "eier"})
    assert "1. Braten" in await text("recipe_find", {"id": 1})
    assert "100%" in await text("cookable", {})
    assert "Used: 2 Stk Eier" in await text("cooked", {"recipe": "rührei"})
    assert "Error:" in await text("cooked", {"recipe": "nope"})
    assert "Vollmilch" in await text("barcode_lookup", {"barcode": EAN})
    assert "Added 1 item" in await text("purchases_add", {"items": json.dumps([{"name": "Brot"}])})
    assert "Brot" in await text("stock_query", {"query": "brot"})


# --- app API --------------------------------------------------------------------------------------


@pytest.fixture
def api(tmp_path, svc):
    clock = Clock()
    log = AppLog(tmp_path / "app.db", keep_events=20, clock=clock)
    ch = AppChannel(log, "42", clock=clock)
    devices = DeviceStore(tmp_path / "app.db", clock=clock)
    code, _ = devices.new_code("42")
    token, _ = devices.redeem(code, "Phone")

    def client(kitchen=svc) -> httpx.AsyncClient:
        app = FastAPI()
        app.include_router(app_api_router(ch, devices, clock=clock, wall=clock, kitchen=kitchen))
        return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")

    yield client, {"Authorization": f"Bearer {token}"}
    log.close()
    devices.close()


async def test_api_kitchen(api):
    client, auth = api
    k = "/api/v1/kitchen"
    async with client() as c:
        assert (await c.get(f"{k}/shopping")).status_code == 401
        assert (await c.get("/api/v1/status", headers=auth)).json()["features"]["kitchen"] is True
        r = await c.post(
            f"{k}/shopping", headers=auth, json={"action": "add", "items": [{"name": "Eier", "qty": 6}]}
        )
        assert r.status_code == 200 and r.json()["items"][0]["text"] == "Eier"
        sid = r.json()["items"][0]["id"]
        r = await c.post(
            f"{k}/shopping", headers=auth, json={"action": "check", "id": sid, "location": "fridge"}
        )
        assert r.json()["items"] == []
        r = await c.get(f"{k}/stock?location=fridge", headers=auth)
        assert r.json()["items"][0]["name"] == "Eier" and "freezer" in r.json()["locations"]
        r = await c.post(f"{k}/stock", headers=auth, json={"action": "remove", "name": "Butter"})
        assert r.status_code == 404
        r = await c.post(f"{k}/stock", headers=auth, json={"action": "add", "name": "Milch", "qty": "x"})
        assert r.status_code == 400
        r = await c.post(
            f"{k}/stock",
            headers=auth,
            json={"action": "add", "name": "Milch", "qty": 1, "unit": "l", "best_before": "2026-12-11"},
        )
        assert r.status_code == 200
        assert (await c.get(f"{k}/expiring?days=2", headers=auth)).json()["items"][0]["name"] == "Milch"
        r = await c.post(
            f"{k}/recipes",
            headers=auth,
            json={
                "title": "Omelett",
                "servings": 1,
                "ingredients": [{"name": "Eier", "qty": 3}],
                "steps": ["x"],
            },
        )
        rid = r.json()["recipe"]["id"]
        assert (await c.get(f"{k}/recipes?q=omel", headers=auth)).json()["recipes"][0]["id"] == rid
        detail = (await c.get(f"{k}/recipes/{rid}", headers=auth)).json()
        assert detail["steps"] == ["x"] and detail["coverage"]["share"] == 1
        assert (await c.get(f"{k}/recipes/999", headers=auth)).status_code == 404
        cookable = (await c.get(f"{k}/cookable?servings=3", headers=auth)).json()["recipes"]
        assert cookable[0]["missing"] == [{"name": "Eier", "qty": 3.0, "unit": "pcs"}]
        r = await c.post(f"{k}/recipes/{rid}/shop-missing", headers=auth, json={"servings": 3})
        assert r.json()["added"][0]["text"] == "Eier"
        r = await c.post(f"{k}/recipes/{rid}/cooked", headers=auth, json={})
        assert r.json()["used"] == [{"name": "Eier", "qty": 3.0, "unit": "pcs"}]
        assert (
            await c.post(f"{k}/recipes/{rid}/cooked", headers=auth, json={"servings": "a"})
        ).status_code == 400
        r = await c.post(f"{k}/purchases", headers=auth, json={"items": [{"barcode": EAN}]})
        assert r.json()["added"][0]["name"] == "Vollmilch" and r.json()["added"][0]["location"] == "fridge"
        assert (await c.post(f"{k}/purchases", headers=auth, json={"items": []})).status_code == 400
        assert (await c.get(f"{k}/barcode/{EAN}", headers=auth)).json()["source"] == "local"
        assert (await c.get(f"{k}/barcode/abc", headers=auth)).status_code == 400
    async with client(kitchen=None) as c:
        assert (await c.get(f"{k}/shopping", headers=auth)).status_code == 404
        assert (await c.get("/api/v1/status", headers=auth)).json()["features"]["kitchen"] is False


async def test_api_barcode_upstream_error(api, svc):
    client, auth = api
    svc.off = OpenFoodFacts(off_transport([], status=503, body={}))
    async with client() as c:
        assert (await c.get(f"/api/v1/kitchen/barcode/{EAN}", headers=auth)).status_code == 502


# --- Discord slash commands -----------------------------------------------------------------------


async def test_slash_commands():
    calls: list[tuple[str, bool]] = []

    async def run(interaction, text, ephemeral):
        calls.append((text, ephemeral))

    cmds = {c.name: c for c in build_commands(["shop", "stock", "cook"], run)}
    assert set(cmds) == {"shop", "stock", "cook"}
    await cmds["shop"].callback(None, action="add", items="2 l Milch, Eier")
    await cmds["shop"].callback(None, action="list")
    await cmds["stock"].callback(None, filter="fridge")
    await cmds["cook"].callback(None)
    assert [t for t, _ in calls] == ["/shop add 2 l Milch, Eier", "/shop", "/stock fridge", "/cook"]


# --- shared kitchen (share points) ----------------------------------------------------------------


def test_busy_timeout_and_added_by_instance(tmp_path):
    db = tmp_path / "shared" / "kitchen.db"
    alice = KitchenStore(db, today=lambda: TODAY, instance="alice")
    bob = KitchenStore(db, today=lambda: TODAY, instance="bob")
    assert alice._db.execute("PRAGMA busy_timeout").fetchone()[0] == 5000
    alice.shopping_add("Milch")
    bob.shopping_add("Eier")
    assert [(i.text, i.added_by_instance) for i in bob.shopping()] == [("Milch", "alice"), ("Eier", "bob")]
    bob.stock_add("Reis", 500, "g")
    rice = alice.stock()[0]
    assert rice.added_by_instance == "bob" and rice.json()["added_by_instance"] == "bob"
    from personal_claude_assistant.kitchen.service import shop_line, stock_line

    milk, eggs = alice.shopping()
    assert shop_line(milk, "bob").endswith("(added by alice)") and "added by" not in shop_line(milk, "alice")
    assert shop_line(eggs, "bob") == f"#{eggs.id} Eier"
    assert stock_line(alice.stock()[0], TODAY, "alice").endswith("(added by bob)")
    assert "Milch (added by alice)" in KitchenService(bob).shopping_text()
    alice.close()
    bob.close()


def test_added_by_instance_migrates_old_db(tmp_path):
    import sqlite3

    db = tmp_path / "kitchen.db"
    con = sqlite3.connect(db)
    con.executescript(
        "CREATE TABLE shopping (id INTEGER PRIMARY KEY AUTOINCREMENT, product_id INTEGER, text TEXT NOT NULL,"
        " qty REAL, unit TEXT, added_by TEXT NOT NULL DEFAULT 'user', checked INTEGER NOT NULL DEFAULT 0,"
        " created TEXT); INSERT INTO shopping (text) VALUES ('Brot');"
    )
    con.commit()
    con.close()
    s = KitchenStore(db, today=lambda: TODAY)
    item = s.shopping()[0]
    assert item.text == "Brot" and item.added_by_instance is None and item.json()["added_by_instance"] is None
    for table in ("shopping", "stock", "cook_log"):
        assert "added_by_instance" in {r[1] for r in s._db.execute(f"PRAGMA table_info({table})")}
    s.close()


def test_classic_store_has_no_instance(store):
    assert store.shopping_add("Milch").added_by_instance is None


@pytest.mark.parametrize(
    ("fn", "value"),
    [
        ("_clean_name", "  "),
        ("_clean_name", None),
        ("_bb", "31.12."),
        ("_qty", True),
        ("_qty", "abc"),
        ("_qty", -1),
        ("_qty", float("nan")),
        ("_qty", 1e10),
    ],
)
def test_store_input_validation_rejects(fn, value):
    from personal_claude_assistant.kitchen import store

    with pytest.raises(ValueError):
        getattr(store, fn)(value)
