from __future__ import annotations

import importlib.util
from datetime import date
from pathlib import Path

import pytest

from personal_claude_assistant.kitchen.nonfood import HOUSEHOLD, is_nonfood
from personal_claude_assistant.kitchen.service import KitchenService
from personal_claude_assistant.kitchen.store import KitchenStore, norm_location

TODAY = date(2026, 12, 21)


@pytest.fixture
def store(tmp_path: Path):
    s = KitchenStore(tmp_path / "kitchen.db", today=lambda: TODAY)
    s.shelf_life = {}
    yield s
    s.close()


@pytest.mark.parametrize(
    "name",
    ["Deo Spray", "Nivea Deodorant", "Shampoo Repair", "Haarspülung", "Duschgel Sport", "Zahnpasta",
     "Müllbeutel 35l", "Schwämme 10er", "Spülmittel Zitrone", "Waschmittel Color", "Toilettenpapier",
     "Küchenrolle", "Batterien AA", "LED Leuchte", "Bin bags", "Kitchen roll"],
)  # fmt: skip
def test_nonfood_keywords(name: str) -> None:
    assert is_nonfood(name)


@pytest.mark.parametrize(
    "name",
    ["Red Bull Energy Drink", "Monster Energy", "Milch", "Creme fraiche", "Nusscreme", "Hackfleisch",
     "Lachs", "Schwammerl", "Ledersalami"],
)  # fmt: skip
def test_food_stays_food(name: str) -> None:
    assert not is_nonfood(name)


def test_category_and_extra_keywords() -> None:
    assert is_nonfood("Something", "Drogerie")
    assert not is_nonfood("Katzenstreu")
    assert is_nonfood("Katzenstreu fein", extra=["Katzenstreu"])


def test_location_aliases() -> None:
    for word in ("household", "Haushalt", "Bad", "bathroom"):
        assert norm_location(word) == HOUSEHOLD


def test_new_nonfood_goes_to_household_and_food_logic_skips_it(store: KitchenStore) -> None:
    deo = store.stock_add("Deo Spray", 1)
    assert deo.location == HOUSEHOLD and deo.best_before is None
    store.nonfood_keywords = ["Katzenstreu"]
    assert store.stock_add("Katzenstreu", 1).location == HOUSEHOLD
    assert HOUSEHOLD in store.locations()
    assert {s.name for s in store.stock(location="Haushalt")} == {"Deo Spray", "Katzenstreu"}
    store.stock_add("Shampoo", 1, location="household", best_before="2026-12-22")
    assert store.expiring(5) == []
    assert store.eat_soon("household") == []
    store.recipe_add("Odd", [{"name": "Shampoo", "qty": 1}])
    c = store.coverage("Odd")
    assert c.share == 0 and [m.name for m in c.missing] == ["Shampoo"]


async def test_purchases_land_in_household(store: KitchenStore) -> None:
    svc = KitchenService(store)
    res = await svc.purchases_add([{"name": "Müllbeutel 35l"}, {"name": "Milch", "category": "dairy"}])
    locs = {a["name"]: a["location"] for a in res["added"]}
    assert locs == {"Müllbeutel 35l": HOUSEHOLD, "Milch": "fridge"}
    res = await svc.purchases_add([{"name": "Schwamm", "location": "storage"}])  # explicit location wins
    assert res["added"][0]["location"] == "storage"


def _script():
    path = Path(__file__).parent.parent / "scripts" / "kitchen_nonfood_cleanup.py"
    spec = importlib.util.spec_from_file_location("kitchen_nonfood_cleanup", path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_cleanup_script_dry_run_apply_and_fill(tmp_path: Path) -> None:
    mod = _script()
    db = tmp_path / "kitchen.db"
    s = KitchenStore(db)
    s.stock_add("Deo Spray", 2, location="storage")
    s.stock_add("Conditioner", 1, location="fridge")
    s.stock_add("Milch", 1, location="fridge")
    s.stock_add("Skyr", 1, location="fridge", best_before="2027-01-30")
    s.close()

    out = mod.run(db, apply=False, fill=True)
    assert "Deo Spray  [storage]" in out and "Conditioner  [fridge]" in out and "DRY RUN" in out
    assert "Milch  ->" in out and "Skyr  ->" not in out
    s = KitchenStore(db)
    assert {r.location for r in s.stock()} == {"storage", "fridge"}  # dry run left the db alone
    s.close()

    out = mod.run(db, apply=True, fill=True)
    assert "backup:" in out and "APPLIED" in out
    assert list(tmp_path.glob("kitchen.db.bak-*"))
    s = KitchenStore(db)
    rows = {r.name: r for r in s.stock()}
    assert rows["Deo Spray"].location == HOUSEHOLD and rows["Conditioner"].location == HOUSEHOLD
    assert rows["Milch"].best_before is not None
    assert rows["Skyr"].best_before == "2027-01-30"
    s.close()
