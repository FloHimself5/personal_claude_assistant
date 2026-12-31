"""Stock that is always there (salt), and the model's repair of badly read recipes. Fakes only."""

import json
from datetime import date

import pytest
from test_recipe_drafts import FakeModel, api, make_importer  # noqa: F401

from personal_claude_assistant.kitchen.merge import MergeGroup, merge_products
from personal_claude_assistant.kitchen.recipe_import import RecipeImporter, spilled
from personal_claude_assistant.kitchen.service import KitchenService
from personal_claude_assistant.kitchen.stocktake import StockTake
from personal_claude_assistant.kitchen.store import KitchenStore
from personal_claude_assistant.kitchen.tools import kitchen_tools

SPILLED = ["Soja Sauce", "Pfeffer", "Butter", "Pilze in Butter anbraten.", "Mit Brühe aufkochen."]
TIDY = {
    "name": "Pilzsuppe",
    "servings": 2,
    "time_min": None,
    "tags": [],
    "ingredients": [
        {"name": "Pilze", "qty": 400, "unit": "g"},
        {"name": "Gemüsebrühe", "qty": 1, "unit": "l"},
        {"name": "Soja Sauce", "qty": None, "unit": ""},
        {"name": "Pfeffer", "qty": None, "unit": ""},
        {"name": "Butter", "qty": None, "unit": ""},
    ],
    "steps": ["Pilze in Butter anbraten.", "Mit Brühe aufkochen."],
}


@pytest.fixture
def store(tmp_path):
    s = KitchenStore(tmp_path / "kitchen.db", today=lambda: date(2026, 12, 31))
    s.storage_only = True
    yield s
    s.close()


@pytest.fixture
def soup(store):
    lines = [{"name": "Pilze", "qty": 400, "unit": "g"}, {"name": "Gemüsebrühe", "qty": 1, "unit": "l"}]
    return store.recipe_add("Pilzsuppe", lines, SPILLED)


def test_always_there_keeps_no_amount(store):
    store.stock_add("Salz", 100)
    assert store.set_always("Salz").always and store.stock() == []
    store.stock_add("Salz", 3)  # adding to it changes nothing
    r = store.recipe_add("Suppe", [{"name": "Salz", "qty": 1, "unit": "TL"}, {"name": "Reis", "qty": 1}])
    c = store.coverage(r.id)
    assert store.stock() == [] and not c.missing and [m.name for m in c.untracked] == ["Reis"]
    store.cooked(r.id)
    assert "Always there: Salz." in KitchenService(store).stock_text()
    with pytest.raises(ValueError, match="always there"):
        store.stock_remove("Salz")
    store.stock_set("Salz", 500, "g")  # an amount by hand: counted again
    assert not store.find_product("Salz").always and store.stock()[0].qty == 500


def test_always_off_forgets_it(store):
    store.set_always("Dill")
    p = store.set_always("Dill", False)
    r = store.recipe_add("Fisch", [{"name": "Dill"}])
    assert not p.always and [m.name for m in store.coverage(r.id).untracked] == ["Dill"]


def test_always_in_stock_take_family_and_merge(store):
    salt = store.set_always("Meersalz")
    take = StockTake(store)
    assert take.propose("storage", [{"name": "Meersalz", "qty": 2, "unit": "", "confidence": 1}]) == []
    take.apply("pantry", [{"product_id": salt.id, "qty": 2}])
    assert store.find_product("Meersalz").always and store.stock() == []
    other = store.ensure_product("Salz grob")
    for p in (salt, other):
        store.update_product(p.id, family="salz")
    r = store.recipe_add("Brot", [{"name": "Salz grob", "qty": 5, "unit": "g"}])
    assert store.coverage(r.id).similar == [{"want": "Salz grob", "have": "Meersalz"}]
    store.stock_add("Salz grob", 5, "g")
    merge_products(store, MergeGroup("Salz", [other.id, salt.id], keep=other.id))
    assert store.find_product("Salz").always and store.stock() == []


def test_spilled():
    assert spilled(SPILLED) and spilled(["Alles verrühren und backen.", "2 EL Mehl"])
    assert not spilled(["Nudeln kochen", "Die Sauce zugeben und kurz ziehen lassen."])
    assert not spilled(["Nudeln vorbereiten.", "Kurz braten.", "Servieren."]) and not spilled([])


async def test_tidy_changes_the_recipe_in_place(store, soup, tmp_path):
    imp = make_importer(store, tmp_path, answer=TIDY)
    did = imp.edit_recipe(soup.id)
    await imp.tidy(did, "Zutaten in den Schritten")
    assert "Zutaten in den Schritten" in imp.extract.calls[0][0]
    assert store.recipe(soup.id).steps == SPILLED  # nothing is saved before the user agrees
    r = imp.commit(did)
    assert r.id == soup.id and r.steps == TIDY["steps"]
    assert [i.name for i in r.ingredients] == ["Pilze", "Gemüsebrühe", "Soja Sauce", "Pfeffer", "Butter"]
    assert r.ingredients[1].shown == (1, "l")


@pytest.mark.parametrize(
    "change",
    [
        {"ingredients": TIDY["ingredients"][1:]},  # the mushrooms' amount is gone
        {"ingredients": [*TIDY["ingredients"][:4]], "steps": ["Pilze anbraten."]},
        {"steps": []},
    ],
)
async def test_tidy_refuses_an_answer_that_lost_something(store, soup, tmp_path, change):
    imp = make_importer(store, tmp_path, answer={**TIDY, **change})
    did = imp.edit_recipe(soup.id)
    with pytest.raises(ValueError, match="left something out"):
        await imp.tidy(did)
    assert imp.draft(did).steps == SPILLED


async def test_import_repairs_a_spilled_reading_by_itself(store, tmp_path):
    bad = {**TIDY, "ingredients": TIDY["ingredients"][:2], "steps": SPILLED}

    class Twice(FakeModel):
        async def __call__(self, prompt, images):
            self.calls.append((prompt, images))
            return json.dumps(bad if len(self.calls) == 1 else TIDY)

    imp = RecipeImporter(store, Twice(TIDY))
    d = await imp.from_text("Omas Suppe, wie immer.")
    assert d.steps == TIDY["steps"] and len(d.ingredients) == 5 and len(imp.extract.calls) == 2
    text = "Pilzsuppe\n400 g Pilze\n1 l Brühe\n" + "\n".join(SPILLED)
    d = await make_importer(store, tmp_path, answer=TIDY).from_text(text)
    assert d.steps == TIDY["steps"]  # the local parser would have put them into the steps
    assert (await RecipeImporter(store).from_text(text)).steps == SPILLED  # without a model: as before


async def test_api_always_and_tidy(api):  # noqa: F811
    c, auth, svc = api
    base = "/api/v1/kitchen"
    r = await c.post(f"{base}/stock", headers=auth, json={"action": "always", "name": "Salz"})
    row = r.json()["items"][0]
    assert (row["name"], row["qty"], row["always"], row["location"]) == ("Salz", None, True, "storage")
    r = await c.post(f"{base}/stock", headers=auth, json={"action": "always", "name": "Salz", "on": False})
    assert r.json()["items"] == []
    svc.importer.extract = FakeModel(TIDY)
    lines = [{"name": "Pilze", "qty": 400, "unit": "g"}, {"name": "Gemüsebrühe", "qty": 1, "unit": "l"}]
    rid = svc.store.recipe_add("Pilzsuppe", lines, SPILLED).id
    did = (await c.post(f"{base}/recipes/{rid}/edit", headers=auth)).json()["draft"]["id"]
    d = (await c.post(f"{base}/recipe-drafts/{did}/tidy", headers=auth, json={})).json()["draft"]
    assert len(d["ingredients"]) == 5 and d["steps"] == TIDY["steps"]
    svc.importer.extract = FakeModel({**TIDY, "ingredients": TIDY["ingredients"][3:]})
    r = await c.post(f"{base}/recipe-drafts/{did}/tidy", headers=auth, json={})
    assert r.status_code == 422 and "left something out" in r.text
    assert (await c.post(f"{base}/recipe-drafts/d99/tidy", headers=auth, json={})).status_code == 404


async def test_chat_tool_tidies_and_drops_the_draft_on_failure(store, soup, tmp_path):
    svc = KitchenService(store)
    svc.importer = make_importer(store, tmp_path, answer=TIDY)
    tools = {t.name: t.handler for t in kitchen_tools(svc)}
    out = (await tools["tidy_recipe"]({"recipe": "Pilzsuppe"}))["content"][0]["text"]
    assert "Draft d1" in out and "Soja Sauce" in out
    svc.importer.extract = FakeModel({**TIDY, "steps": []})
    out = (await tools["tidy_recipe"]({"recipe": "Pilzsuppe"}))["content"][0]["text"]
    assert "left something out" in out and not svc.importer.drafts
    out = (await tools["stock_add"]({"name": "Salz", "always": True}))["content"][0]["text"]
    assert "always there" in out
