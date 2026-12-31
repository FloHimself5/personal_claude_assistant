"""kitchen.storage_only: stock = the storage room, kept by hand; the rest is "not tracked". Fakes only."""

from datetime import date

import pytest
from test_recipe_drafts import api  # noqa: F401

from personal_claude_assistant.kitchen import automations
from personal_claude_assistant.kitchen.commands import run_shop
from personal_claude_assistant.kitchen.service import KitchenService
from personal_claude_assistant.kitchen.stocktake import StockTake
from personal_claude_assistant.kitchen.store import KitchenStore
from personal_claude_assistant.kitchen.tools import KITCHEN_PROMPT, kitchen_prompt, kitchen_tools
from personal_claude_assistant.lidl.match import Decision, put_in_stock
from personal_claude_assistant.lidl.parse import Item


@pytest.fixture
def store(tmp_path):
    s = KitchenStore(tmp_path / "kitchen.db", today=lambda: date(2026, 12, 31))
    s.storage_only = True
    yield s
    s.close()


@pytest.fixture
def svc(store):
    return KitchenService(store, staples=["Salz"])


def recipe(store):
    lines = [("Reis", 200, "g"), ("Milch", 500, "ml"), ("Salz", 1, "TL")]
    return store.recipe_add("Milchreis", [{"name": n, "qty": q, "unit": u} for n, q, u in lines])


async def test_shopping_and_receipts_never_fill_the_stock(svc, store):
    for n in ("Milch", "Reis", "Brot"):
        store.shopping_add(n)
    item, stock = store.shopping_check("Milch")
    assert item.checked and stock is None
    assert run_shop(svc, "done Reis") == "Bought: Reis"
    res = await svc.receipt_add([{"name": "Brot", "qty": 1}, {"name": "Neues Ding", "qty": 2}])
    assert res["checked_off"] == ["Brot"] and res["added"] == []
    await put_in_stock(svc, Decision("new", "Tofu", "fresh"), Item("Tofu"))
    await automations.receipt_stocker(svc)([{"name": "Milch", "qty": 1}])
    assert store.stock() == [] and store.shopping() == []
    assert store.find_product("Tofu") is None  # a receipt line does not even make a product


async def test_by_hand_goes_into_the_storage_room_only(svc, store):
    assert store.stock_add("Joghurt", 1, category="dairy").location == "storage"
    assert store.stock_add("Reis", 1, "kg", "Abstellraum").location == "storage"
    assert store.stock_add("Schwamm", 1).location == "household"
    for bad in (
        lambda: store.stock_add("Milch", 1, "l", "fridge"),
        lambda: store.stock_set("Milch", 1, "l", "freezer"),
        lambda: store.stock_move("Reis", "fridge"),
        lambda: StockTake(store).place("fridge"),
    ):
        with pytest.raises(ValueError, match="Only the storage room"):
            bad()
    assert store.locations() == ["storage", "household"] and StockTake(store).place("pantry") == "storage"
    scanned = await svc.purchases_add([{"name": "Nudeln", "qty": 2}])  # scan mode in the app: by hand
    assert scanned["added"][0]["location"] == "storage"


def test_recipes_judge_only_what_is_kept(svc, store):
    r = recipe(store)
    c = store.coverage(r.id)
    assert (c.share, c.judged, c.missing) == (0.0, 0, [])  # the salt alone says nothing
    assert "nothing known" in svc.cookable_text([c])
    assert [(m.name, m.qty) for m in c.untracked] == [("Reis", 200), ("Milch", 500)]
    store.stock_add("Reis", 150, "g")
    c = store.coverage(r.id)
    assert (c.share, c.judged, c.known_share) == (0.75, 1, 0.375)
    assert [(m.name, m.qty) for m in c.missing] == [("Reis", 50)]
    assert [m.name for m in c.untracked] == ["Milch"] and "not tracked: Milch" in svc.cookable_text([c])
    assert {i.text for i in store.shop_missing(r.id)} == {"Reis", "Milch"}


def test_used_up_is_missing_but_a_removed_mistake_is_not_tracked(store):
    r = recipe(store)
    store._db.execute("INSERT INTO products (name, default_unit) VALUES ('Alt', 'g')")
    old = store.find_product("Alt")
    store._put(old, "storage", 100, "g", None)  # a row from the time of the automatic stock
    store.stock_remove("Alt")
    assert old.id not in store._tracked()
    store.stock_add("Reis", 200, "g")
    store.cooked(r.id)
    assert store.stock() == [] and [m.name for m in store.coverage(r.id).missing] == ["Reis"]
    store._put(old, "storage", 100, "g", None)
    store.stock_set("Alt", 0, "g")  # counted down to nothing
    assert old.id in store._tracked()


async def test_tools_and_prompt(svc, store):
    tools = {t.name: t for t in kitchen_tools(svc)}
    assert "does not change" in tools["shopping_check"].description
    store.shopping_add("Milch")
    out = await tools["purchases_add"].handler({"items": [{"name": "Milch"}]})
    assert "Ticked off the list: Milch" in out["content"][0]["text"] and store.stock() == []
    out = await tools["stock_add"].handler({"name": "Milch", "location": "fridge"})
    assert "Only the storage room" in out["content"][0]["text"]
    assert kitchen_prompt() == KITCHEN_PROMPT and "kept by hand" not in KITCHEN_PROMPT
    assert "storage room" in kitchen_prompt(True) and "fridge/freezer" not in kitchen_prompt(True)


async def test_api_has_no_fridge_and_names_what_is_judged(api, store):  # noqa: F811
    c, auth, svc = api
    svc.store.storage_only = True
    svc.store.recipe_add("Milchreis", [{"name": "Reis", "qty": 200, "unit": "g"}, {"name": "Milch"}])
    svc.store.stock_add("Reis", 1, "kg")
    base = "/api/v1/kitchen"
    assert (await c.get(f"{base}/fridge", headers=auth)).status_code == 404
    row = (await c.get(f"{base}/recipes", headers=auth)).json()["recipes"][0]
    assert (row["share"], row["judged"], row["untracked"]) == (1.0, 1, 1)
    r = await c.post(
        f"{base}/stock", headers=auth, json={"action": "add", "name": "Milch", "location": "fridge"}
    )
    assert r.status_code == 400


async def test_the_switch_off_changes_nothing(tmp_path):
    s = KitchenStore(tmp_path / "k.db", today=lambda: date(2026, 12, 31))
    svc = KitchenService(s, staples=[])
    s.shopping_add("Milch", 1, "l")
    assert s.shopping_check("Milch")[1] is not None
    await svc.receipt_add([{"name": "Käse", "category": "dairy"}])
    assert {(i.name, i.location) for i in s.stock()} >= {("Käse", "fridge")}
    r = recipe(s)
    assert {m.name for m in s.coverage(r.id).missing} == {"Reis", "Salz"} and not s.coverage(r.id).untracked
    s.close()
