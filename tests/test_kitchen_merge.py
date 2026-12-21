"""Merging duplicate kitchen products (kitchen/merge.py + scripts/kitchen_merge_products.py)."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

from personal_claude_assistant.kitchen.merge import (
    MergeGroup,
    apply_group,
    base_key,
    merge_products,
    pick_keep,
    suggest,
)
from personal_claude_assistant.kitchen.store import KitchenStore

ROOT = Path(__file__).resolve().parents[1]


def _script():
    spec = importlib.util.spec_from_file_location("kmp", ROOT / "scripts" / "kitchen_merge_products.py")
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture
def store(tmp_path: Path):
    s = KitchenStore(tmp_path / "kitchen.db")
    yield s
    s.close()


def _setup(store: KitchenStore) -> dict[str, int]:
    shelf = store.ensure_product("helle Soja Sauce", "ml", category="pantry")
    store.add_stock(shelf, 500, "ml")
    store.recipe_add(
        "Ramen",
        [
            {"name": "japanische Sojasoße", "qty": 30, "unit": "ml"},
            {"name": "Sojasauce (dunkel)", "qty": 10, "unit": "ml", "note": "zum Schluss"},
        ],
    )
    store.ensure_product("Sojasoße", "ml")
    store.shopping_add("Sojasoße")
    ids = {p.name: p.id for p in store.products()}
    return ids


def test_merge_moves_rows_keeps_wording_and_aliases(store: KitchenStore) -> None:
    ids = _setup(store)
    group = MergeGroup("Sojasauce", list(ids.values()))
    assert pick_keep(store, group.ids) == ids["helle Soja Sauce"]  # the one on the shelf

    res = merge_products(store, group)

    assert [p.name for p in store.products()] == ["Sojasauce"]
    p = store.products()[0]
    assert p.id == ids["helle Soja Sauce"] and p.category == "pantry"
    assert {"helle Soja Sauce", "japanische Sojasoße", "Sojasauce (dunkel)", "Sojasoße"} == set(p.aliases)
    r = store.recipe(store.recipes()[0].id)
    assert r is not None
    assert [(i.name, i.note) for i in r.ingredients] == [
        ("Sojasauce", "japanische Sojasoße"),
        ("Sojasauce", "Sojasauce (dunkel) · zum Schluss"),
    ]
    assert store.shopping()[0].product_id == p.id
    assert res.moved["recipe_ingredients"] == 2
    cov = store.coverage(r.id)
    assert cov.share == 1.0  # 40 ml needed, 500 ml on the shelf
    assert store.find_product("japanische Sojasoße").id == p.id  # later imports match via alias


def test_merge_rejects_bad_groups(store: KitchenStore) -> None:
    ids = _setup(store)
    first = next(iter(ids.values()))
    with pytest.raises(ValueError):
        merge_products(store, MergeGroup("x", [first]))
    with pytest.raises(LookupError):
        merge_products(store, MergeGroup("x", [first, 9999]))
    with pytest.raises(ValueError):
        merge_products(store, MergeGroup("x", list(ids.values())[:2], keep=9999))
    assert len(store.products()) == len(ids)  # nothing changed


def test_base_key_and_suggest(store: KitchenStore) -> None:
    assert base_key("Hühnerbrühe (siehe Seite 25)") == base_key("Hühnerbrühe")
    assert base_key("Mizuna oder Spinat") == base_key("Mizuna")
    for name in ("Chiliöl (siehe Seite 29)", "Chiliöl", "Zucker"):
        store.ensure_product(name)
    groups = suggest(store)
    assert [(g.name, len(g.ids)) for g in groups] == [("Chiliöl", 2)]


def test_script_dry_run_leaves_db_and_apply_backs_up(tmp_path: Path, store: KitchenStore) -> None:
    ids = _setup(store)
    db = tmp_path / "kitchen.db"
    plan = tmp_path / "plan.json"
    plan.write_text(json.dumps([{"name": "Sojasauce", "ids": list(ids.values())}]), encoding="utf-8")
    mod = _script()

    groups = [mod.MergeGroup.parse(x) for x in json.loads(plan.read_text())]
    out = mod.run(db, groups, apply=False)
    assert "DRY RUN: 1 merge groups, 0 similar groups, products 4 -> 1" in out
    assert len(store.products()) == 4
    assert not list(tmp_path.glob("kitchen.db.bak-*"))

    assert mod.main(["--db", str(db), "--plan", str(plan), "--apply"]) == 0
    assert len(store.products()) == 1
    assert len(list(tmp_path.glob("kitchen.db.bak-*"))) == 1


def test_merge_keeps_family_or_fills_it(store: KitchenStore) -> None:
    ids = _setup(store)
    store.set_family([ids["Sojasoße"]], "Soja")
    merge_products(store, MergeGroup("Sojasauce", [ids["helle Soja Sauce"], ids["Sojasoße"]]))
    assert store.product(ids["helle Soja Sauce"]).family == "Soja"  # type: ignore[union-attr]


def test_similar_mode_links_without_merging(store: KitchenStore) -> None:
    ids = _setup(store)
    with pytest.raises(ValueError):
        MergeGroup.parse({"name": "x", "ids": [1, 2], "mode": "fuse"})
    g = MergeGroup.parse({"name": "Sojasauce", "ids": list(ids.values()), "mode": "similar"})
    assert apply_group(store, g) == 0
    assert len(store.products()) == 4
    assert {p.family for p in store.products()} == {"Sojasauce"}
    c = store.coverage("Ramen")
    assert c.share == 1.0 and c.missing == [] and len(c.similar) == 2


def test_script_similar_groups_and_clear_families(tmp_path: Path, store: KitchenStore) -> None:
    ids = _setup(store)
    db = tmp_path / "kitchen.db"
    plan = [
        MergeGroup("Sojasoße", [ids["Sojasoße"], ids["japanische Sojasoße"]]),
        MergeGroup("Sojasauce", [ids["helle Soja Sauce"], ids["Sojasauce (dunkel)"]], mode="similar"),
    ]
    mod = _script()
    out = mod.run(db, plan, apply=False)
    assert out.index("merge groups:") < out.index("similar groups:")
    assert "DRY RUN: 1 merge groups, 1 similar groups, products 4 -> 3" in out
    assert "cookable before: Ramen 0%" in out and "cookable after:  Ramen 50%" in out
    assert {p.family for p in store.products()} == {None}  # dry run

    mod.run(db, plan[1:], apply=True)
    assert len(store.products()) == 4 and store.coverage("Ramen").share == 0.5
    assert mod.main(["--db", str(db), "--clear-families", "--apply"]) == 0
    assert {p.family for p in store.products()} == {None}
    assert len(list(tmp_path.glob("kitchen.db.bak-*"))) >= 1
