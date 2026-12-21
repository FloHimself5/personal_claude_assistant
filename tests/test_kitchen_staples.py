"""Kitchen staples (salt, oil, ...): always available in recipe coverage, never on the shopping list."""

from datetime import date
from pathlib import Path

import pytest

from personal_claude_assistant.config import KitchenConfig
from personal_claude_assistant.kitchen.service import KitchenService
from personal_claude_assistant.kitchen.store import KitchenStore

TODAY = date(2026, 12, 21)


@pytest.fixture
def store(tmp_path: Path):
    s = KitchenStore(tmp_path / "kitchen.db", today=lambda: TODAY)
    s.recipe_add(
        "Reis gesalzen",
        [
            {"name": "Reis", "qty": 200, "unit": "g"},
            {"name": "Salz", "qty": 5, "unit": "g"},
            {"name": "Rapsöl", "qty": 1, "unit": "EL"},
        ],
    )
    s.stock_add("Reis", 1, "kg")
    yield s
    s.close()


def test_default_config_staples():
    assert "Salz" in KitchenConfig().staples
    assert KitchenConfig(staples=[]).staples == []


def test_staple_counts_as_available_and_not_missing(store):
    KitchenService(store, staples=["Salz", "Pflanzenöl"])
    oil = store.find_product("Rapsöl")
    store.update_product(oil.id, name="Pflanzenöl", aliases=["Rapsöl", "Speiseöl"])
    c = store.coverage("Reis gesalzen")
    assert c.share == pytest.approx(1.0)
    assert c.missing == []
    assert sorted(c.staples) == ["Pflanzenöl", "Salz"]
    assert c.json()["staples"] == c.staples
    assert store.cookable()[0].share == pytest.approx(1.0)


def test_shop_missing_skips_staples(store):
    store.staples = ["Salz"]
    added = store.shop_missing("Reis gesalzen")
    assert [i.text for i in added] == ["Rapsöl"]


def test_empty_list_disables(store):
    KitchenService(store, staples=[])
    c = store.coverage("Reis gesalzen")
    assert {m.name for m in c.missing} == {"Salz", "Rapsöl"}
    assert c.staples == []


def test_plural_and_unknown_staples(store):
    store.staples = ["Salze", "Trüffel"]  # plural-tolerant; unknown names are skipped
    assert store.staple_ids() == {store.find_product("Salz").id}
