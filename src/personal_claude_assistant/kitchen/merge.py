"""Merge duplicate products (different spellings of the same thing) into one.

Recipes, stock and shopping rows move to the kept product; the other names become its aliases, so
later imports and stock entries match it. An ingredient whose wording differs from the kept name keeps
that wording as its note ("Hühnerbrühe (siehe Seite 25)" stays readable in the recipe).

Real variants (light vs dark soy sauce) are not merged: a plan group with ``"mode": "similar"`` only puts
them in one family, so one stands in for the other when a recipe checks stock (undo: clear the family).
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any

from .store import KitchenStore, Product
from .units import name_key, stem

_PAREN = re.compile(r"\([^)]*\)")
_NOTE_SQL = (
    "UPDATE recipe_ingredients SET note=CASE WHEN note IS NULL OR note='' THEN ? "
    "ELSE ? || ' · ' || note END WHERE product_id=?"
)


MODES = ("merge", "similar")


@dataclass
class MergeGroup:
    name: str
    ids: list[int]
    keep: int | None = None
    mode: str = "merge"
    """"merge": one product (spelling duplicates); "similar": keep them apart, same family."""

    @classmethod
    def parse(cls, raw: dict[str, Any]) -> MergeGroup:
        ids = [int(i) for i in raw.get("ids") or []]
        keep = raw.get("keep")
        mode = str(raw.get("mode") or "merge").strip().lower()
        if mode not in MODES:
            raise ValueError(f"unknown mode {mode!r} (merge|similar)")
        return cls(str(raw.get("name") or "").strip(), ids, int(keep) if keep is not None else None, mode)


@dataclass
class MergeResult:
    kept: int
    name: str
    removed: list[int] = field(default_factory=list)
    moved: dict[str, int] = field(default_factory=dict)


def refs(store: KitchenStore, product_id: int) -> dict[str, int]:
    """How many recipe/stock/shopping rows point at a product."""
    db = store._db
    out = {}
    for table in ("recipe_ingredients", "stock", "shopping"):
        (n,) = db.execute(f"SELECT COUNT(*) FROM {table} WHERE product_id=?", (product_id,)).fetchone()
        out[table] = n
    return out


def pick_keep(store: KitchenStore, ids: list[int]) -> int:
    """The member with stock first (the real thing on the shelf), then the most recipe uses."""

    def score(pid: int) -> tuple[int, int, int]:
        r = refs(store, pid)
        return (r["stock"], r["recipe_ingredients"] + r["shopping"], -pid)

    return max(ids, key=score)


def _merge_names(keep: Product, others: list[Product], new_name: str) -> list[str]:
    seen = {name_key(new_name)}
    out: list[str] = []
    for n in [keep.name, *keep.aliases, *(x for o in others for x in (o.name, *o.aliases))]:
        k = name_key(n)
        if k and k not in seen:
            seen.add(k)
            out.append(n)
    return out


def merge_products(store: KitchenStore, group: MergeGroup) -> MergeResult:
    """Merge ``group.ids`` into one product named ``group.name`` (one transaction)."""
    ids = list(dict.fromkeys(group.ids))
    products = {pid: store.product(pid) for pid in ids}
    missing = [pid for pid, p in products.items() if p is None]
    if missing:
        raise LookupError(f"no such product: {', '.join(map(str, missing))}")
    if len(ids) < 2:
        raise ValueError("a merge needs at least two products")
    keep_id = group.keep if group.keep is not None else pick_keep(store, ids)
    if keep_id not in products:
        raise ValueError(f"keep #{keep_id} is not in the group")
    keep = products[keep_id]
    assert keep is not None
    others = [p for pid, p in products.items() if pid != keep_id and p is not None]
    name = group.name or keep.name
    result = MergeResult(keep_id, name, [o.id for o in others], {})
    db = store._db
    try:
        # Old wording into the note first (kept product too, when it is renamed), then move the rows.
        for p in (keep, *others):
            if name_key(p.name) != name_key(name):
                db.execute(_NOTE_SQL, (p.name, p.name, p.id))
        for o in others:
            for table in ("recipe_ingredients", "stock", "shopping"):
                cur = db.execute(f"UPDATE {table} SET product_id=? WHERE product_id=?", (keep_id, o.id))
                result.moved[table] = result.moved.get(table, 0) + cur.rowcount
        fill = {
            col: next((getattr(o, col) for o in others if getattr(o, col)), None)
            for col in ("category", "barcode", "brand", "min_qty", "family")
            if not getattr(keep, col)
        }
        fill = {k: v for k, v in fill.items() if v is not None}
        sets = {"name": name, "aliases": json.dumps(_merge_names(keep, others, name), ensure_ascii=False)}
        sets.update(fill)
        cols = ", ".join(f"{k}=?" for k in sets)
        db.execute(f"UPDATE products SET {cols} WHERE id=?", (*sets.values(), keep_id))
        marks = ",".join("?" * len(others))
        for flag in ("tracked", "always"):
            best = f"(SELECT max({flag}) FROM products WHERE id IN ({marks}))"
            db.execute(
                f"UPDATE products SET {flag}=max({flag}, {best}) WHERE id=?",
                (*(o.id for o in others), keep_id),
            )
        if any(p.always for p in (keep, *others)):  # no amounts beside "always there"
            db.execute("DELETE FROM stock WHERE product_id=?", (keep_id,))
        db.executemany("DELETE FROM products WHERE id=?", [(o.id,) for o in others])
        db.commit()
    except Exception:
        db.rollback()
        raise
    return result


def link_similar(store: KitchenStore, group: MergeGroup) -> list[Product]:
    """Put ``group.ids`` in one family (named ``group.name``, else the first product's name)."""
    ids = list(dict.fromkeys(group.ids))
    if len(ids) < 2:
        raise ValueError("a similar group needs at least two products")
    first = store.product(ids[0])
    family = group.name or (first.name if first else "")
    return store.set_family(ids, family)


def apply_group(store: KitchenStore, group: MergeGroup) -> int:
    """Merge or link one plan group; returns the number of rows moved (0 for a similar group)."""
    if group.mode == "similar":
        link_similar(store, group)
        return 0
    return sum(merge_products(store, group).moved.values())


def base_key(name: str) -> str:
    """Comparison key for suggestions: no "(siehe Seite 25)" notes, no "oder ..." alternative, singular."""
    s = _PAREN.sub(" ", name)
    s = re.split(r"\boder\b|,", s, maxsplit=1)[0]
    return stem(name_key(s))


def suggest(store: KitchenStore) -> list[MergeGroup]:
    """Products whose base keys match (a starting point; a person checks the plan before applying)."""
    by: dict[str, list[Product]] = {}
    for p in store.products():
        k = base_key(p.name)
        if k:
            by.setdefault(k, []).append(p)
    out = []
    for group in by.values():
        if len(group) > 1:
            ids = [p.id for p in group]
            keep = pick_keep(store, ids)
            name = min((" ".join(_PAREN.sub(" ", p.name).split()) or p.name for p in group), key=len)
            out.append(MergeGroup(name, ids, keep))
    out.sort(key=lambda g: g.name.lower())
    return out
