"""Saved recipes: units stay as written, edit in place through a draft, delete. Fakes only."""

import sqlite3
from datetime import date

import pytest
from test_recipe_drafts import api, make_importer, store  # noqa: F401

from personal_claude_assistant.kitchen.recipe_import import RecipeImporter
from personal_claude_assistant.kitchen.service import KitchenService
from personal_claude_assistant.kitchen.store import KitchenStore

LINES = [
    {"name": "Olivenöl", "qty": 2, "unit": "EL"},
    {"name": "flour", "qty": 1.5, "unit": "cups"},
    {"name": "Mehl", "qty": 200, "unit": "Gramm"},
    {"name": "Petersilie", "qty": 1, "unit": "Bund", "optional": True},
]


@pytest.fixture
def pasta(store):  # noqa: F811
    return store.recipe_add("Pasta", LINES, ["2 EL Öl erhitzen"], 2, 20, ["schnell"], None, "Notiz")


def test_units_stay_as_written_and_stock_still_calculates(store, pasta):  # noqa: F811
    shown = [(i["qty"], i["unit"]) for i in pasta.json()["ingredients"]]
    assert shown == [(2, "EL"), (1.5, "cups"), (200, "g"), (1, "bund")]
    assert [(i.qty, i.unit) for i in pasta.ingredients][:2] == [(30, "ml"), (360, "ml")]
    assert "2 EL Olivenöl" in KitchenService(store).recipe_text(pasta)
    store.stock_add("Olivenöl", 500, "ml")
    store.cooked(pasta.id)
    oil = store.find_product("Olivenöl")
    assert store.total(oil.id, "ml") == 470  # two spoons are taken off the bottle


def test_older_recipes_without_the_written_unit(tmp_path):
    path = tmp_path / "k.db"
    s = KitchenStore(path, today=lambda: date(2026, 12, 31))
    rid = s.recipe_add("Alt", [{"name": "Öl", "qty": 30, "unit": "ml"}]).id
    s.close()
    db = sqlite3.connect(path)
    for col in ("as_qty", "as_unit"):
        db.execute(f"ALTER TABLE recipe_ingredients DROP COLUMN {col}")
    db.commit()
    db.close()
    s = KitchenStore(path, today=lambda: date(2026, 12, 31))
    assert s.recipe(rid).json()["ingredients"][0]["unit"] == "ml"
    s.close()


def test_edit_in_place_keeps_everything_else(store, tmp_path, pasta):  # noqa: F811
    store.recipe_image_set(pasta.id, b"full", b"thumb")
    store.cooked(pasta.id)
    imp = make_importer(store, tmp_path)
    did = imp.edit_recipe(pasta.id)
    j = imp.draft_json(did)
    assert j["edit_id"] == pasta.id and j["duplicate"] is None  # not a duplicate of itself
    assert (j["ingredients"][0]["qty"], j["ingredients"][0]["unit"]) == (2, "EL")
    assert imp.drafts_json() == []  # a half-done edit does not wait in "Drafts to review"
    lines = j["ingredients"]
    lines[0]["qty"] = 3
    imp.update(
        did, {"title": "Pasta neu", "ingredients": [*lines, "1 TL Salz"], "steps": ["Kochen", "Essen"]}
    )
    r = imp.commit(did)
    assert r.id == pasta.id and len(store.recipes()) == 1 and not imp.drafts
    assert (r.title, r.steps, r.tags, r.notes) == (
        "Pasta neu",
        ["Kochen", "Essen"],
        ["schnell"],
        "Notiz",
    )
    assert r.ingredients[0].shown == (3, "EL") and r.ingredients[0].qty == 45
    assert r.ingredients[3].optional and r.ingredients[4].shown == (1, "TL")
    assert r.image and r.last_cooked and len(store.cook_log()) == 1


def test_a_second_edit_replaces_the_unfinished_one(store, tmp_path, pasta):  # noqa: F811
    imp = make_importer(store, tmp_path)
    first = imp.edit_recipe(pasta.id)
    second = imp.edit_recipe(pasta.id)
    assert list(imp.drafts) == [second] and first != second
    again = RecipeImporter(store)  # after a restart it is still an edit, not a new recipe
    assert again.draft(second).edit_id == pasta.id
    store.recipe_delete(pasta.id)
    with pytest.raises(LookupError):
        again.commit(second)
    assert store.recipes() == []


async def test_api_edit_and_delete(api, store, pasta):  # noqa: F811
    c, auth, _svc = api
    base = "/api/v1/kitchen"
    d = (await c.post(f"{base}/recipes/{pasta.id}/edit", headers=auth)).json()["draft"]
    await c.patch(f"{base}/recipe-drafts/{d['id']}", headers=auth, json={"title": "Neu"})
    saved = (await c.post(f"{base}/recipe-drafts/{d['id']}/save", headers=auth, json={})).json()
    assert saved["ok"] and saved["recipe"]["id"] == pasta.id and saved["recipe"]["title"] == "Neu"
    assert (await c.post(f"{base}/recipes/999/edit", headers=auth)).status_code == 404
    r = await c.delete(f"{base}/recipes/{pasta.id}", headers=auth)
    assert r.status_code == 200 and r.json()["deleted"]["title"] == "Neu"
    assert (await c.delete(f"{base}/recipes/{pasta.id}", headers=auth)).status_code == 404
    assert store.recipe(pasta.id) is None and store.find_product("Olivenöl") is not None
