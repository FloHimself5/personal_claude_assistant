"""SQLite kitchen store (`data/kitchen.db`): products, stock, shopping list, recipes, cook log + the logic.

Quantities are stored in base units (g, ml, pcs, or an unknown unit as given). Products are matched by name,
alias or barcode (case/umlaut-insensitive, simple plurals). Methods raise ValueError for bad input and
LookupError for unknown products/recipes/entries.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

from personal_claude_assistant.util.db import connect as locked_connect

from .nonfood import HOUSEHOLD, is_nonfood
from .units import as_written, name_key, normalize, stem

LOCATIONS = ("storage", "fridge", "freezer", HOUSEHOLD)
FOOD_EXCLUDED = frozenset({HOUSEHOLD})
"""Locations the food logic skips (coverage, cookable, expiring, eat soon, default best-before)."""
BY_HAND_LOCATIONS = ("storage", HOUSEHOLD)
"""The places of a stock that is only the storage room (``KitchenStore.storage_only``)."""
BUSY_TIMEOUT_MS = 5000
"""Several instances may share one kitchen.db (share points): a writer waits instead of failing."""
LOCATION_ALIASES = {
    "vorrat": "storage",
    "speisekammer": "storage",
    "schrank": "storage",
    "pantry": "storage",
    "vorratsraum": "storage",
    "vorratskammer": "storage",
    "abstellraum": "storage",
    "abstellkammer": "storage",
    "storage room": "storage",
    "storeroom": "storage",
    "kuehlschrank": "fridge",
    "kuhlschrank": "fridge",
    "kuehl": "fridge",
    "tiefkuehl": "freezer",
    "tiefkuehler": "freezer",
    "gefrierschrank": "freezer",
    "gefrierfach": "freezer",
    "tk": "freezer",
    "haushalt": HOUSEHOLD,
    "bad": HOUSEHOLD,
    "badezimmer": HOUSEHOLD,
    "bathroom": HOUSEHOLD,
    "drogerie": HOUSEHOLD,
    "nonfood": HOUSEHOLD,
    "non food": HOUSEHOLD,
}
CATEGORY_LOCATION = {"dairy": "fridge", "meat": "fridge", "fresh": "fridge", "frozen": "freezer"}
ADDED_BY = ("user", "auto", "recipe")
EXPIRY_BONUS_DAYS = 3
MAX_NAME = 120
PORTION = {"pcs": 1.0, "g": 150.0, "ml": 200.0}
"""One serving taken by "ate some" without an amount (other units: 1)."""

_SCHEMA = """
CREATE TABLE IF NOT EXISTS products (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    default_unit TEXT NOT NULL DEFAULT 'pcs',
    category TEXT,
    barcode TEXT,
    min_qty REAL,
    aliases TEXT NOT NULL DEFAULT '[]'
);
CREATE TABLE IF NOT EXISTS stock (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    product_id INTEGER NOT NULL REFERENCES products(id) ON DELETE CASCADE,
    location TEXT NOT NULL,
    qty REAL NOT NULL,
    unit TEXT NOT NULL,
    best_before TEXT,
    updated TEXT
);
CREATE TABLE IF NOT EXISTS shopping (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    product_id INTEGER REFERENCES products(id) ON DELETE SET NULL,
    text TEXT NOT NULL,
    qty REAL,
    unit TEXT,
    added_by TEXT NOT NULL DEFAULT 'user',
    checked INTEGER NOT NULL DEFAULT 0,
    created TEXT
);
CREATE TABLE IF NOT EXISTS recipes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    servings INTEGER NOT NULL DEFAULT 2,
    time_min INTEGER,
    tags TEXT NOT NULL DEFAULT '[]',
    source_url TEXT,
    notes TEXT,
    rating INTEGER,
    last_cooked TEXT
);
CREATE TABLE IF NOT EXISTS recipe_ingredients (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    recipe_id INTEGER NOT NULL REFERENCES recipes(id) ON DELETE CASCADE,
    product_id INTEGER NOT NULL REFERENCES products(id),
    qty REAL,
    unit TEXT NOT NULL DEFAULT 'pcs',
    optional INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS recipe_steps (
    recipe_id INTEGER NOT NULL REFERENCES recipes(id) ON DELETE CASCADE,
    n INTEGER NOT NULL,
    text TEXT NOT NULL,
    PRIMARY KEY (recipe_id, n)
);
CREATE TABLE IF NOT EXISTS cook_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    recipe_id INTEGER NOT NULL REFERENCES recipes(id) ON DELETE CASCADE,
    date TEXT NOT NULL,
    servings INTEGER
);
CREATE INDEX IF NOT EXISTS stock_product ON stock(product_id);
CREATE INDEX IF NOT EXISTS ingredients_recipe ON recipe_ingredients(recipe_id);
CREATE TABLE IF NOT EXISTS waste (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    product_id INTEGER REFERENCES products(id) ON DELETE SET NULL,
    name TEXT NOT NULL,
    qty REAL NOT NULL,
    unit TEXT NOT NULL,
    date TEXT NOT NULL,
    added_by_instance TEXT
);
CREATE TABLE IF NOT EXISTS recipe_drafts (
    id TEXT PRIMARY KEY,
    data TEXT NOT NULL
);
"""
# Columns added after the first schema (idempotent ALTERs): table -> [(column, declaration)].
_COLUMNS: dict[str, list[tuple[str, str]]] = {
    "products": [("brand", "TEXT"), ("pack_qty", "REAL"), ("pack_unit", "TEXT"), ("created", "TEXT")]
    # family: products with the same non-empty family are "similar" (light/dark soy sauce): one stands in
    # for the other when a recipe checks stock. One family per product.
    + [("family", "TEXT")]
    # tracked: was put into the storage room by hand once (storage_only); then "none left" means missing
    + [("tracked", "INTEGER NOT NULL DEFAULT 0")]
    # always: "always there" (salt, onions): no amount is kept, recipes count it as at home
    + [("always", "INTEGER NOT NULL DEFAULT 0")],
    # added_by_instance: the Jarvis instance that created the row (share points; NULL: classic mode or
    # older rows). Not "added_by", which on shopping is the source (user|auto|recipe).
    "shopping": [("checked_at", "TEXT"), ("added_by_instance", "TEXT")],
    "stock": [("added_by_instance", "TEXT")],
    "cook_log": [("added_by_instance", "TEXT")],
    # qty/unit are base units for the stock; as_qty/as_unit the amount as the recipe says it (NULL: the same)
    "recipe_ingredients": [("note", "TEXT"), ("as_qty", "REAL"), ("as_unit", "TEXT")],
    # image: file name of the dish photo in <kitchen dir>/recipe-images/ (set from the app, never import)
    "recipes": [("created", "TEXT"), ("image", "TEXT")],
}


@dataclass
class Product:
    id: int
    name: str
    default_unit: str
    category: str | None
    barcode: str | None
    min_qty: float | None
    aliases: list[str]
    brand: str | None = None
    pack_qty: float | None = None
    pack_unit: str | None = None
    family: str | None = None
    always: bool = False

    def json(self) -> dict[str, Any]:
        return dict(self.__dict__)


@dataclass
class StockItem:
    id: int
    product_id: int
    name: str
    location: str
    qty: float
    unit: str
    best_before: str | None
    updated: str | None
    added_by_instance: str | None = None

    def json(self) -> dict[str, Any]:
        return dict(self.__dict__)


@dataclass
class ShopItem:
    id: int
    product_id: int | None
    text: str
    qty: float | None
    unit: str | None
    added_by: str
    checked: bool
    created: str | None
    added_by_instance: str | None = None

    def json(self) -> dict[str, Any]:
        return dict(self.__dict__)


@dataclass
class Ingredient:
    product_id: int
    name: str
    qty: float | None
    unit: str
    optional: bool
    note: str | None = None
    as_qty: float | None = None
    as_unit: str | None = None

    @property
    def shown(self) -> tuple[float | None, str]:
        """The amount as the recipe says it ("2 EL"); ``qty``/``unit`` are the base unit for the stock."""
        return (self.as_qty, self.as_unit) if self.as_unit else (self.qty, self.unit)

    def json(self) -> dict[str, Any]:
        """For people: ``qty``/``unit`` as written."""
        d = {k: v for k, v in self.__dict__.items() if k not in ("as_qty", "as_unit")}
        d["qty"], d["unit"] = self.shown
        return d


def image_url(recipe_id: int, image: str | None) -> str | None:
    """App path of a recipe's dish photo, versioned by the file's hash (cache key), or None."""
    if not image:
        return None
    version = image.rsplit("-", 1)[-1].split(".", 1)[0]
    return f"/api/v1/kitchen/recipes/{recipe_id}/image?v={version}"


@dataclass
class Recipe:
    id: int
    title: str
    servings: int
    time_min: int | None
    tags: list[str]
    source_url: str | None
    notes: str | None
    rating: int | None
    last_cooked: str | None
    image: str | None = None
    ingredients: list[Ingredient] = field(default_factory=list)
    steps: list[str] = field(default_factory=list)

    def json(self, full: bool = True) -> dict[str, Any]:
        d = {k: v for k, v in self.__dict__.items() if k not in ("ingredients", "steps")}
        d["image"] = image_url(self.id, self.image)
        if full:
            d["ingredients"] = [i.json() for i in self.ingredients]
            d["steps"] = list(self.steps)
        return d


@dataclass
class Missing:
    name: str
    qty: float | None
    unit: str

    def json(self) -> dict[str, Any]:
        return dict(self.__dict__)


@dataclass
class Cookable:
    recipe: Recipe
    score: float
    share: float
    """Share of required ingredients covered by stock (0..1), partial amounts count proportionally."""
    missing: list[Missing]
    expiring: list[str]
    servings: int
    staples: list[str] = field(default_factory=list)
    """Required ingredients counted as covered because they are staples (salt, oil, ...)."""
    similar: list[dict[str, str]] = field(default_factory=list)
    """Ingredients covered by a similar product in stock: [{"want": recipe name, "have": stocked name}]."""
    untracked: list[Missing] = field(default_factory=list)
    """Required ingredients that are never kept in the storage room (``storage_only``): whether they are there
    is unknown, so they are neither missing nor part of ``share``. The whole amount."""
    judged: int = 0
    """How many ingredients ``share`` is about."""

    @property
    def known_share(self) -> float:
        """``share`` of the whole recipe, "not tracked" counted as not there: for ranking, so that one jar of
        rice does not make a dish with seven unknown ingredients the best one."""
        n = self.judged + len(self.untracked)
        return self.share * self.judged / n if n else self.share

    def json(self) -> dict[str, Any]:
        return {
            "recipe": self.recipe.json(full=False),
            "score": round(self.score, 3),
            "share": round(self.share, 3),
            "servings": self.servings,
            "missing": [m.json() for m in self.missing],
            "expiring": self.expiring,
            "staples": self.staples,
            "similar": self.similar,
            "untracked": [m.json() for m in self.untracked],
            "judged": self.judged,
        }


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def norm_location(value: str | None) -> str | None:
    """storage|fridge|freezer (German words too) or a custom lowercase name; None/"" -> None."""
    if value is None or not value.strip():
        return None
    key = name_key(value)
    if key in LOCATIONS:
        return key
    if key in LOCATION_ALIASES:
        return LOCATION_ALIASES[key]
    if not key:
        raise ValueError("Invalid location.")
    return key[:40]


def _prefix(short: str, word: str) -> bool:
    return len(short) >= 3 and word.startswith(short)


def _clean_name(name: str | None) -> str:
    name = " ".join((name or "").split())[:MAX_NAME]
    if not name:
        raise ValueError("Empty name.")
    return name


def _bb(value: str | None) -> str | None:
    if value is None or not str(value).strip():
        return None
    try:
        return date.fromisoformat(str(value).strip()[:10]).isoformat()
    except ValueError:
        raise ValueError("Invalid best_before: use YYYY-MM-DD.") from None


def _qty(value: Any) -> float | None:
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        raise ValueError("qty must be a number")
    try:
        q = float(str(value).replace(",", "."))
    except ValueError:
        raise ValueError("qty must be a number") from None
    if q < 0 or q != q or q > 1e9:
        raise ValueError("qty must be a positive number")
    return q


class KitchenStore:
    def __init__(
        self, path: Path, today: Callable[[], date] = date.today, instance: str | None = None
    ) -> None:
        """``instance``: this Jarvis's name, stored as ``added_by_instance`` on new rows (None: classic)."""
        path.parent.mkdir(parents=True, exist_ok=True)
        self.images_dir = path.parent / "recipe-images"
        """Dish photos ``<recipe id>-<hash>.jpg`` (+ ``.thumb.jpg``) next to kitchen.db (shared too)."""
        self.today = today
        self.instance = instance
        self.on_low: Callable[[Product, float, str], bool] | None = None
        """Low-stock hook (kitchen/automations.py): True = taken over, no direct shopping entry."""
        self.staples: list[str] = []
        """Product names always counted as in stock for recipes (set by the service from config)."""
        self.nonfood_keywords: list[str] = []
        """Extra keywords for kitchen/nonfood.py (config ``kitchen.nonfood_keywords``)."""
        self.storage_only = False
        """Stock is only the storage room, kept by hand (config ``kitchen.storage_only``)."""
        self._db = locked_connect(path, timeout=BUSY_TIMEOUT_MS / 1000)
        self._db.execute(f"PRAGMA busy_timeout={BUSY_TIMEOUT_MS}")
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute("PRAGMA foreign_keys=ON")
        self._migrate()

    def _migrate(self) -> None:
        self._db.executescript(_SCHEMA)
        for table, cols in _COLUMNS.items():
            have = {r[1] for r in self._db.execute(f"PRAGMA table_info({table})")}
            for col, decl in cols:
                if col not in have:
                    self._db.execute(f"ALTER TABLE {table} ADD COLUMN {col} {decl}")
        self._db.commit()

    def close(self) -> None:
        self._db.close()

    # ---- recipe import drafts (survive a restart) -----------------------------------------------
    def draft_put(self, draft_id: str, data: dict[str, Any]) -> None:
        self._db.execute(
            "INSERT INTO recipe_drafts (id, data) VALUES (?,?) "
            "ON CONFLICT(id) DO UPDATE SET data=excluded.data",
            (draft_id, json.dumps(data, ensure_ascii=False)),
        )
        self._db.commit()

    def draft_delete(self, draft_id: str) -> None:
        self._db.execute("DELETE FROM recipe_drafts WHERE id=?", (draft_id,))
        self._db.commit()

    def drafts_all(self) -> dict[str, dict[str, Any]]:
        out: dict[str, dict[str, Any]] = {}
        for did, raw in self._db.execute("SELECT id, data FROM recipe_drafts"):
            try:
                out[did] = json.loads(raw)
            except ValueError:
                continue
        return out

    # ---- products ------------------------------------------------------------------------------

    _PCOLS = (
        "id, name, default_unit, category, barcode, min_qty, aliases, brand, pack_qty, pack_unit, family, "
        "always"
    )

    def _product(self, row: Any) -> Product:
        p = Product(*row)
        p.aliases = json.loads(p.aliases or "[]")  # type: ignore[arg-type]
        p.always = bool(p.always)
        return p

    def product(self, product_id: int) -> Product | None:
        row = self._db.execute(f"SELECT {self._PCOLS} FROM products WHERE id=?", (product_id,)).fetchone()
        return self._product(row) if row else None

    def products(self) -> list[Product]:
        rows = self._db.execute(f"SELECT {self._PCOLS} FROM products ORDER BY name")
        return [self._product(r) for r in rows]

    def find_product(self, name: str | None = None, barcode: str | None = None) -> Product | None:
        """By barcode, else name/alias: exact key first, then singular/plural-tolerant."""
        if barcode:
            row = self._db.execute(
                f"SELECT {self._PCOLS} FROM products WHERE barcode=?", (str(barcode).strip(),)
            ).fetchone()
            if row:
                return self._product(row)
        if not name or not name_key(name):
            return None
        key = name_key(name)
        products = self.products()
        for p in products:
            if name_key(p.name) == key or key in (name_key(a) for a in p.aliases):
                return p
        sk = stem(key)
        for p in products:
            if stem(name_key(p.name)) == sk or sk in (stem(name_key(a)) for a in p.aliases):
                return p
        return None

    def ensure_product(
        self,
        name: str,
        unit: str | None = None,
        category: str | None = None,
        barcode: str | None = None,
        brand: str | None = None,
        pack: tuple[float | None, str] | None = None,
    ) -> Product:
        """Existing match (filling in a missing barcode/category), else a new product."""
        p = self.find_product(name, barcode)
        if p is not None:
            sets: dict[str, Any] = {}
            if barcode and not p.barcode:
                sets["barcode"] = str(barcode).strip()
            if category and not p.category:
                sets["category"] = category
            if sets:
                self.update_product(p.id, **sets)
                p = self.product(p.id) or p
            return p
        _, base = normalize(None, unit if unit else (pack[1] if pack else None))
        cur = self._db.execute(
            "INSERT INTO products (name, default_unit, category, barcode, brand, pack_qty, pack_unit, "
            "created) VALUES (?,?,?,?,?,?,?,?)",
            (
                _clean_name(name),
                base,
                category,
                str(barcode).strip() if barcode else None,
                brand,
                pack[0] if pack else None,
                pack[1] if pack else None,
                _now(),
            ),
        )
        self._db.commit()
        out = self.product(cur.lastrowid or 0)
        assert out
        return out

    def update_product(self, product_id: int, **fields: Any) -> Product:
        allowed = {"name", "default_unit", "category", "barcode", "min_qty", "aliases", "brand", "family"}
        bad = set(fields) - allowed
        if bad:
            raise ValueError(f"unknown product fields: {', '.join(sorted(bad))}")
        if "aliases" in fields:
            aliases = [_clean_name(a) for a in fields["aliases"] or []]
            fields["aliases"] = json.dumps(aliases, ensure_ascii=False)
        if "name" in fields:
            fields["name"] = _clean_name(fields["name"])
        if fields:
            cols = ", ".join(f"{k}=?" for k in fields)
            self._db.execute(f"UPDATE products SET {cols} WHERE id=?", (*fields.values(), product_id))
            self._db.commit()
        p = self.product(product_id)
        if p is None:
            raise LookupError(f"No product #{product_id}.")
        return p

    def set_min(self, name: str, min_qty: float | None, unit: str | None = None) -> Product:
        """Minimum stock (0/None clears); may put the product on the shopping list right away."""
        p = self.ensure_product(name, unit)
        q, base = normalize(_qty(min_qty), unit or p.default_unit)
        if q:
            p = self.update_product(p.id, min_qty=q, default_unit=base)
        else:
            p = self.update_product(p.id, min_qty=None)
        self.check_min(p)
        return p

    def default_location(self, p: Product) -> str:
        if is_nonfood(p.name, p.category, self.nonfood_keywords):
            return HOUSEHOLD
        if self.storage_only:
            return "storage"
        return CATEGORY_LOCATION.get((p.category or "").lower(), "storage")

    def _place(self, location: str | None) -> str | None:
        """``norm_location`` that refuses places this kitchen does not keep."""
        loc = norm_location(location)
        if self.storage_only and loc is not None and loc not in BY_HAND_LOCATIONS:
            raise ValueError(f"Only the storage room is kept as stock, not '{loc}'.")
        return loc

    def track(self, product_id: int) -> None:
        """The product is one that is kept in the storage room."""
        if self.storage_only:
            self._db.execute("UPDATE products SET tracked=1 WHERE id=? AND tracked=0", (product_id,))
            self._db.commit()

    def always_there(self) -> list[Product]:
        """Products that are simply always at home (salt, onions): no amount is kept."""
        return [p for p in self.products() if p.always]

    def set_always(self, name: str, on: bool = True) -> Product:
        """Mark ``name`` as always there; its amounts go. Off: not known again, until an amount is set."""
        p = self.ensure_product(name) if on else self._need_product(name)
        if on:
            self._db.execute("DELETE FROM stock WHERE product_id=?", (p.id,))
        self._db.execute("UPDATE products SET always=? WHERE id=?", (int(on), p.id))
        self._db.commit()
        return self.product(p.id) or p

    def _not_always(self, p: Product) -> None:
        if p.always:
            raise ValueError(f"{p.name} is marked as always there, so no amount is kept.")

    def _tracked(self) -> set[int]:
        return {i for (i,) in self._db.execute("SELECT id FROM products WHERE tracked=1")}

    # ---- stock ---------------------------------------------------------------------------------

    _SCOLS = (
        "s.id, s.product_id, p.name, s.location, s.qty, s.unit, s.best_before, s.updated, s.added_by_instance"
    )

    def stock(self, location: str | None = None, query: str | None = None) -> list[StockItem]:
        sql = f"SELECT {self._SCOLS} FROM stock s JOIN products p ON p.id=s.product_id"
        args: list[Any] = []
        if location:
            sql += " WHERE s.location=?"
            args.append(norm_location(location))
        sql += " ORDER BY s.location, p.name, s.best_before IS NULL, s.best_before"
        items = [StockItem(*r) for r in self._db.execute(sql, args)]
        if query and name_key(query):
            q = name_key(query)
            match = self.find_product(query)
            mid = match.id if match is not None else None
            items = [i for i in items if q in name_key(i.name) or i.product_id == mid]
        return items

    def stock_of(self, product_id: int, location: str | None = None) -> list[StockItem]:
        sql = f"SELECT {self._SCOLS} FROM stock s JOIN products p ON p.id=s.product_id WHERE s.product_id=?"
        args: list[Any] = [product_id]
        if location:
            sql += " AND s.location=?"
            args.append(location)
        sql += " ORDER BY s.best_before IS NULL, s.best_before, s.id"
        return [StockItem(*r) for r in self._db.execute(sql, args)]

    def food_stock_of(self, product_id: int) -> list[StockItem]:
        """Stock rows the food logic counts (household and other non-food locations left out)."""
        return [r for r in self.stock_of(product_id) if r.location not in FOOD_EXCLUDED]

    def total(self, product_id: int, unit: str) -> float:
        row = self._db.execute(
            "SELECT COALESCE(SUM(qty), 0) FROM stock WHERE product_id=? AND unit=?", (product_id, unit)
        ).fetchone()
        return float(row[0])

    def locations(self) -> list[str]:
        if self.storage_only:
            return list(BY_HAND_LOCATIONS)
        used = [r[0] for r in self._db.execute("SELECT DISTINCT location FROM stock ORDER BY location")]
        return [*LOCATIONS, *(x for x in used if x not in LOCATIONS)]

    def _amount(self, p: Product, qty: Any, unit: str | None) -> tuple[float, str]:
        """Quantity in base units; no qty -> the pack size, else 1 piece."""
        q = _qty(qty)
        if p.pack_qty and not unit:  # "2" of a product with a known pack size = 2 packs
            b, base = normalize(p.pack_qty * (1.0 if q is None else q), p.pack_unit)
            return float(b or 0), base
        if q is None:
            q = 1.0
        if not unit and p.default_unit not in ("g", "ml", "pcs"):
            return q, p.default_unit  # custom unit products ("Dose"): a bare number means that unit
        b, base = normalize(q, unit)
        return float(b or 0), base

    def add_stock(
        self,
        p: Product,
        qty: Any = None,
        unit: str | None = None,
        location: str | None = None,
        best_before: str | None = None,
    ) -> StockItem:
        q, base = self._amount(p, qty, unit)
        if p.always:  # nothing to add up: it is there
            return StockItem(-p.id, p.id, p.name, self.default_location(p), q, base, None, None)
        loc = self._place(location) or self.default_location(p)
        bb = _bb(best_before)
        row = self._db.execute(
            "SELECT id FROM stock WHERE product_id=? AND location=? AND unit=? AND best_before IS ?",
            (p.id, loc, base, bb),
        ).fetchone()
        if row:
            self._db.execute("UPDATE stock SET qty=qty+?, updated=? WHERE id=?", (q, _now(), row[0]))
            sid = row[0]
        else:
            cur = self._db.execute(
                "INSERT INTO stock (product_id, location, qty, unit, best_before, updated, "
                "added_by_instance) VALUES (?,?,?,?,?,?,?)",
                (p.id, loc, q, base, bb, _now(), self.instance),
            )
            sid = cur.lastrowid
        self._db.commit()
        self.track(p.id)
        return self._stock_row(sid)

    def _stock_row(self, sid: Any) -> StockItem:
        row = self._db.execute(
            f"SELECT {self._SCOLS} FROM stock s JOIN products p ON p.id=s.product_id WHERE s.id=?", (sid,)
        ).fetchone()
        return StockItem(*row)

    def stock_add(
        self,
        name: str,
        qty: Any = None,
        unit: str | None = None,
        location: str | None = None,
        best_before: str | None = None,
        category: str | None = None,
    ) -> StockItem:
        return self.add_stock(self.ensure_product(name, unit, category), qty, unit, location, best_before)

    def _need_product(self, name: str) -> Product:
        p = self.find_product(name)
        if p is None:
            raise LookupError(f"Unknown product: {name}.")
        return p

    def stock_remove(
        self, name: str, qty: Any = None, unit: str | None = None, location: str | None = None
    ) -> tuple[Product, float, str]:
        """Take `qty` (all when None) out of stock, soonest best-before first. Returns what was removed."""
        p = self._need_product(name)
        self._not_always(p)
        loc = norm_location(location)
        rows = self.stock_of(p.id, loc)
        if not rows:
            raise LookupError(f"No {p.name} in stock" + (f" ({loc})." if loc else "."))
        q = _qty(qty)
        if q is None:
            ids = [r.id for r in rows]
            self._db.execute(f"DELETE FROM stock WHERE id IN ({','.join('?' * len(ids))})", ids)
            self._db.commit()
            self.check_min(p)
            units = {r.unit for r in rows}
            return p, sum(r.qty for r in rows), units.pop() if len(units) == 1 else ""
        units = {r.unit for r in rows}
        need, base = normalize(q, unit or (p.default_unit if p.default_unit in units else None))
        removed = self._take(rows, float(need or 0), base)
        self._db.commit()
        if removed == 0 and not any(r.unit == base for r in rows):
            raise ValueError(f"{p.name} is stocked in {', '.join(sorted(units))}, not {base}.")
        self.check_min(p)
        return p, removed, base

    def _take(self, rows: Iterable[StockItem], need: float, base: str) -> float:
        removed = 0.0
        for r in rows:
            if need <= 1e-9:
                break
            if r.unit != base:
                continue
            take = min(r.qty, need)
            if take >= r.qty - 1e-9:
                self._db.execute("DELETE FROM stock WHERE id=?", (r.id,))
            else:
                self._db.execute("UPDATE stock SET qty=qty-?, updated=? WHERE id=?", (take, _now(), r.id))
            need -= take
            removed += take
        return removed

    def stock_move(
        self,
        name: str,
        to_location: str,
        from_location: str | None = None,
        qty: Any = None,
        unit: str | None = None,
    ) -> tuple[Product, float, str]:
        """Move stock to `to_location` (all of it, or `qty`), keeping unit and best-before and merging
        into what is already there. Without `from_location` everything stocked elsewhere moves."""
        p = self._need_product(name)
        to = self._place(to_location)
        if to is None:
            raise ValueError("Say where to move it.")
        src = norm_location(from_location)
        rows = [r for r in self.stock_of(p.id, src) if r.location != to]
        if not rows:
            raise LookupError(f"No {p.name} to move" + (f" from {src}." if src else "."))
        q = _qty(qty)
        units = {r.unit for r in rows}
        if q is None:
            need, base = None, ""
        else:
            need, base = normalize(q, unit or (p.default_unit if p.default_unit in units else None))
            if base not in units:
                raise ValueError(f"{p.name} is stocked in {', '.join(sorted(units))}, not {base}.")
        moved, left = 0.0, float(need or 0)
        for r in rows:
            if need is not None and (r.unit != base or left <= 1e-9):
                continue
            take = r.qty if need is None else min(r.qty, left)
            left -= take
            if take >= r.qty - 1e-9:
                self._db.execute("DELETE FROM stock WHERE id=?", (r.id,))
            else:
                self._db.execute("UPDATE stock SET qty=qty-?, updated=? WHERE id=?", (take, _now(), r.id))
            self._put(p, to, take, r.unit, r.best_before)
            moved += take
        self._db.commit()
        return p, moved, base or (rows[0].unit if len(units) == 1 else "")

    def _put(self, p: Product, loc: str, qty: float, unit: str, best_before: str | None) -> None:
        row = self._db.execute(
            "SELECT id FROM stock WHERE product_id=? AND location=? AND unit=? AND best_before IS ?",
            (p.id, loc, unit, best_before),
        ).fetchone()
        if row:
            self._db.execute("UPDATE stock SET qty=qty+?, updated=? WHERE id=?", (qty, _now(), row[0]))
        else:
            self._db.execute(
                "INSERT INTO stock (product_id, location, qty, unit, best_before, updated, "
                "added_by_instance) VALUES (?,?,?,?,?,?,?)",
                (p.id, loc, qty, unit, best_before, _now(), self.instance),
            )

    def stock_set(
        self,
        name: str,
        qty: Any,
        unit: str | None = None,
        location: str | None = None,
        best_before: str | None = None,
    ) -> StockItem | None:
        """Replace the product's stock at that location with exactly `qty` (0 = none left)."""
        p = self.ensure_product(name, unit)
        loc = self._place(location) or self.default_location(p)
        if p.always:  # an amount given by hand: from now on it is counted
            p = self.set_always(p.name, False)
            self.track(p.id)
        gone = self._db.execute("DELETE FROM stock WHERE product_id=? AND location=?", (p.id, loc)).rowcount
        self._db.commit()
        if gone:  # counted down to nothing: used up, so it is missing from now on
            self.track(p.id)
        item = None
        if (_qty(qty) or 0) > 0:
            item = self.add_stock(p, qty, unit, loc, best_before)
        self.check_min(p)
        return item

    def check_min(self, p: Product) -> ShopItem | None:
        """Below min_qty -> one auto entry on the shopping list (never a duplicate)."""
        p = self.product(p.id) or p
        if not p.min_qty:
            return None
        have = self.total(p.id, p.default_unit)
        if have >= p.min_qty - 1e-9 or self.open_entry(p.id) is not None:
            return None
        need = p.min_qty - have
        if self.on_low is not None and self.on_low(p, need, p.default_unit):
            return None
        return self.shopping_add(p.name, need, p.default_unit, added_by="auto")

    def expiring(self, days: int) -> list[StockItem]:
        limit = (self.today() + timedelta(days=days)).isoformat()
        sql = (
            f"SELECT {self._SCOLS} FROM stock s JOIN products p ON p.id=s.product_id "
            "WHERE s.best_before IS NOT NULL AND s.best_before<=? ORDER BY s.best_before, p.name"
        )
        return [StockItem(*r) for r in self._db.execute(sql, (limit,)) if r[3] not in FOOD_EXCLUDED]

    # ---- fridge: eat soon, ate / used up / thrown away --------------------------------------------

    def days_left(self, best_before: str | None) -> int | None:
        return (date.fromisoformat(best_before) - self.today()).days if best_before else None

    def eat_soon(self, location: str = "fridge") -> list[dict[str, Any]]:
        """Stock at `location`, soonest best-before first (expired flagged), undated last."""
        if norm_location(location) in FOOD_EXCLUDED:
            return []
        rows = self.stock(location=location)
        rows.sort(key=lambda r: (r.best_before is None, r.best_before or "", name_key(r.name)))
        out = []
        for r in rows:
            left = self.days_left(r.best_before)
            out.append(
                {
                    "id": r.id,
                    "product_id": r.product_id,
                    "product": r.name,
                    "qty": r.qty,
                    "unit": r.unit,
                    "best_before": r.best_before,
                    "days_left": left,
                    "expired": left is not None and left < 0,
                }
            )
        return out

    def _row(self, sid: Any) -> StockItem:
        if isinstance(sid, bool):
            raise ValueError("id must be a stock row id")
        try:
            n = int(sid)
        except (TypeError, ValueError):
            raise ValueError("id must be a stock row id") from None
        row = self._db.execute(
            f"SELECT {self._SCOLS} FROM stock s JOIN products p ON p.id=s.product_id WHERE s.id=?", (n,)
        ).fetchone()
        if row is None:
            raise LookupError("Stock entry not found (already gone?).")
        return StockItem(*row)

    def _take_row(self, r: StockItem, qty: float) -> float:
        take = min(r.qty, qty)
        if take >= r.qty - 1e-9:
            self._db.execute("DELETE FROM stock WHERE id=?", (r.id,))
        else:
            self._db.execute("UPDATE stock SET qty=qty-?, updated=? WHERE id=?", (take, _now(), r.id))
        return take

    def stock_action(self, sid: Any, action: str, qty: Any = None) -> dict[str, Any]:
        """One stock row: ``ate`` (qty in the row's unit, default one portion), ``used_up`` (row gone) or
        ``thrown`` (row or qty gone, logged as waste). Returns {action, product, qty, unit, left}."""
        if action not in ("ate", "used_up", "thrown"):
            raise ValueError("action must be ate, used_up or thrown")
        r = self._row(sid)
        q = _qty(qty)
        if action == "used_up" or (action == "thrown" and q is None):
            q = r.qty
        elif q is None:
            q = PORTION.get(r.unit, 1.0)
        took = self._take_row(r, q)
        waste_id = self._log_waste(r.product_id, r.name, took, r.unit) if action == "thrown" else None
        self._db.commit()
        p = self.product(r.product_id)
        if p is not None:
            self.check_min(p)
        return {
            "action": action,
            "id": r.id,
            "product_id": r.product_id,
            "product": r.name,
            "qty": took,
            "unit": r.unit,
            "left": max(0.0, r.qty - took),
            "location": r.location,
            "best_before": r.best_before,
            "waste_id": waste_id,
        }

    def stock_undo(self, done: dict[str, Any]) -> None:
        """Reverse a `stock_action` result: the amount goes back (same place and date), a waste entry
        it logged is dropped."""
        p = self.product(int(done.get("product_id") or 0)) if done.get("product_id") else None
        p = p or self._need_product(str(done.get("product") or ""))
        q = _qty(done.get("qty"))
        unit, loc = str(done.get("unit") or ""), norm_location(done.get("location"))
        if not q or not unit or not loc:
            raise ValueError("undo needs product, qty, unit and location")
        self._put(p, loc, q, unit, _bb(done.get("best_before")))
        if done.get("waste_id"):
            self._db.execute("DELETE FROM waste WHERE id=?", (int(done["waste_id"]),))
        self._db.commit()

    def consume(
        self,
        name: str,
        qty: Any = None,
        unit: str | None = None,
        location: str | None = None,
        thrown: bool = False,
    ) -> tuple[Product, float, str]:
        """Eaten (or thrown away) by name: no qty = one portion of the soonest-dated row (thrown: all of
        it). Thrown amounts go to the waste log. Returns (product, removed, unit)."""
        p = self._need_product(name)
        self._not_always(p)
        loc = norm_location(location)
        rows = self.stock_of(p.id, loc)
        if not rows:
            raise LookupError(f"No {p.name} in stock" + (f" ({loc})." if loc else "."))
        self.track(p.id)
        if _qty(qty) is None:
            if thrown:
                for r in rows:
                    self._log_waste(p.id, p.name, r.qty, r.unit)
                _, took, base = self.stock_remove(name, None, None, location)
                return p, took, base
            r = rows[0]
            took = self._take_row(r, PORTION.get(r.unit, 1.0))
            self._db.commit()
            self.check_min(p)
            return p, took, r.unit
        p, took, base = self.stock_remove(name, qty, unit, location)
        if thrown and took:
            self._log_waste(p.id, p.name, took, base)
            self._db.commit()
        return p, took, base

    def find_stocked(self, name: str) -> Product | None:
        """Product match for eating/throwing away: exact/alias/plural first, else a product in stock whose
        name contains the words ("Skyr" -> "Skyr Natur"), the soonest-dated one when several fit."""
        p = self.find_product(name)
        if p is not None or not name_key(name):
            return p
        words = [stem(w) for w in name_key(name).split()]
        rows = sorted(self.stock(), key=lambda r: (r.best_before is None, r.best_before or ""))
        for r in rows:
            have = [stem(w) for w in name_key(r.name).split()]
            if all(any(_prefix(w, h) or _prefix(h, w) for h in have) for w in words):
                return self.product(r.product_id)
        return None

    def _log_waste(self, product_id: int | None, name: str, qty: float, unit: str) -> int | None:
        return self._db.execute(
            "INSERT INTO waste (product_id, name, qty, unit, date, added_by_instance) VALUES (?,?,?,?,?,?)",
            (product_id, name, qty, unit, self.today().isoformat(), self.instance),
        ).lastrowid

    def waste(self, days: int = 90) -> list[dict[str, Any]]:
        """Waste log entries of the last `days` days, newest first."""
        since = (self.today() - timedelta(days=days)).isoformat()
        rows = self._db.execute(
            "SELECT id, product_id, name, qty, unit, date, added_by_instance FROM waste WHERE date>=? "
            "ORDER BY date DESC, id DESC",
            (since,),
        )
        keys = ("id", "product_id", "product", "qty", "unit", "date", "added_by_instance")
        return [dict(zip(keys, r, strict=True)) for r in rows]

    # ---- shopping ------------------------------------------------------------------------------

    _HCOLS = "id, product_id, text, qty, unit, added_by, checked, created, added_by_instance"

    def _shop(self, row: Any) -> ShopItem:
        item = ShopItem(*row)
        item.checked = bool(item.checked)
        return item

    def shopping(self, include_checked: bool = False) -> list[ShopItem]:
        sql = f"SELECT {self._HCOLS} FROM shopping"
        if not include_checked:
            sql += " WHERE checked=0"
        sql += " ORDER BY checked, id"
        return [self._shop(r) for r in self._db.execute(sql)]

    def shop_item(self, item_id: int) -> ShopItem | None:
        row = self._db.execute(f"SELECT {self._HCOLS} FROM shopping WHERE id=?", (item_id,)).fetchone()
        return self._shop(row) if row else None

    def open_entry(self, product_id: int | None, text: str | None = None) -> ShopItem | None:
        for item in self.shopping():
            if product_id is not None and item.product_id == product_id:
                return item
            if text and item.product_id is None and stem(name_key(item.text)) == stem(name_key(text)):
                return item
        return None

    def shopping_add(
        self, name: str, qty: Any = None, unit: str | None = None, added_by: str = "user"
    ) -> ShopItem:
        """Add or merge (same product/name, open entry: quantities add up when the units fit)."""
        if added_by not in ADDED_BY:
            raise ValueError("added_by must be user, auto or recipe")
        name = _clean_name(name)
        p = self.find_product(name)
        q, base = normalize(_qty(qty), unit) if _qty(qty) is not None else (None, None)
        existing = self.open_entry(p.id if p else None, name)
        if existing is not None:
            if q is not None and existing.qty is not None and existing.unit == base and added_by != "auto":
                self._db.execute("UPDATE shopping SET qty=qty+? WHERE id=?", (q, existing.id))
                self._db.commit()
            elif q is not None and existing.qty is None:
                self._db.execute("UPDATE shopping SET qty=?, unit=? WHERE id=?", (q, base, existing.id))
                self._db.commit()
            return self.shop_item(existing.id) or existing
        cur = self._db.execute(
            "INSERT INTO shopping (product_id, text, qty, unit, added_by, created, added_by_instance) "
            "VALUES (?,?,?,?,?,?,?)",
            (p.id if p else None, p.name if p else name, q, base, added_by, _now(), self.instance),
        )
        self._db.commit()
        out = self.shop_item(cur.lastrowid or 0)
        assert out
        return out

    def find_shop(self, ref: str | int) -> ShopItem:
        """Open entry by id ("3", "#3") or name."""
        s = str(ref).strip().lstrip("#")
        if s.isdigit():
            item = self.shop_item(int(s))
            if item is None:
                raise LookupError(f"No shopping entry #{s}.")
            return item
        p = self.find_product(s)
        item = self.open_entry(p.id if p else None, s)
        if item is None:
            key = name_key(s)
            item = next((i for i in self.shopping() if key and key in name_key(i.text)), None)
        if item is None:
            raise LookupError(f"'{s}' is not on the shopping list.")
        return item

    def shopping_check(
        self,
        ref: str | int,
        location: str | None = None,
        qty: Any = None,
        unit: str | None = None,
        best_before: str | None = None,
    ) -> tuple[ShopItem, StockItem | None]:
        """Bought: tick it off and put it into stock (location defaults by category). With ``storage_only``
        it is only ticked off and the stock is None."""
        item = self.find_shop(ref)
        if item.checked:
            return item, None
        self._db.execute("UPDATE shopping SET checked=1, checked_at=? WHERE id=?", (_now(), item.id))
        self._db.commit()
        if self.storage_only:
            return self.shop_item(item.id) or item, None
        p = self.product(item.product_id) if item.product_id else None
        if p is None:
            p = self.ensure_product(item.text, item.unit)
            self._db.execute("UPDATE shopping SET product_id=? WHERE id=?", (p.id, item.id))
            self._db.commit()
        if qty is None and item.qty is not None:  # a bare count ("2 Milch") = packs when the size is known
            qty, unit = item.qty, None if item.unit == "pcs" else item.unit
        stock = self.add_stock(p, qty, unit, location, best_before)
        return self.shop_item(item.id) or item, stock

    def shopping_remove(self, ref: str | int) -> ShopItem:
        item = self.find_shop(ref)
        self._db.execute("DELETE FROM shopping WHERE id=?", (item.id,))
        self._db.commit()
        return item

    def shopping_uncheck(self, ids: Iterable[int]) -> int:
        """Put ticked entries back on the list (undo of a receipt tick-off)."""
        n = 0
        for i in ids:
            n += self._db.execute("UPDATE shopping SET checked=0, checked_at=NULL WHERE id=?", (i,)).rowcount
        self._db.commit()
        return n

    def stock_snapshot(self) -> dict[int, float]:
        """Stock row id -> qty (to diff what an operation added)."""
        return {s.id: s.qty for s in self.stock()}

    def stock_take_back(self, sid: int, qty: float) -> None:
        """Take `qty` back out of one stock row (deleted when nothing is left); undo of an addition."""
        row = self._db.execute("SELECT qty FROM stock WHERE id=?", (sid,)).fetchone()
        if row is None:
            return
        if row[0] - qty <= 1e-9:
            self._db.execute("DELETE FROM stock WHERE id=?", (sid,))
        else:
            self._db.execute("UPDATE stock SET qty=qty-?, updated=? WHERE id=?", (qty, _now(), sid))
        self._db.commit()

    def shopping_clear_checked(self) -> int:
        cur = self._db.execute("DELETE FROM shopping WHERE checked=1")
        self._db.commit()
        return cur.rowcount

    def tick_off_name(self, name: str) -> str | None:
        """Mark the open entry called ``name`` as bought (product or free text); its text or None."""
        p = self.find_product(name)
        item = self.open_entry(p.id if p else None, p.name if p else name)
        if item is None:
            return None
        self._db.execute("UPDATE shopping SET checked=1, checked_at=? WHERE id=?", (_now(), item.id))
        self._db.commit()
        return item.text

    def tick_off(self, p: Product) -> ShopItem | None:
        """Mark the open entry for `p` as bought (no stock change; used after purchases)."""
        item = self.open_entry(p.id, p.name)
        if item is None:
            return None
        self._db.execute(
            "UPDATE shopping SET checked=1, checked_at=?, product_id=? WHERE id=?", (_now(), p.id, item.id)
        )
        self._db.commit()
        return self.shop_item(item.id)

    # ---- recipes -------------------------------------------------------------------------------

    _RCOLS = "id, title, servings, time_min, tags, source_url, notes, rating, last_cooked, image"

    def recipe_add(
        self,
        title: str,
        ingredients: list[dict[str, Any]],
        steps: list[str] | None = None,
        servings: int = 2,
        time_min: int | None = None,
        tags: list[str] | None = None,
        source_url: str | None = None,
        notes: str | None = None,
    ) -> Recipe:
        title, servings, parts = self._recipe_parts(title, ingredients, servings)
        try:  # one transaction: a crash or error never leaves a recipe without its ingredients/steps
            cur = self._db.execute(
                "INSERT INTO recipes (title, servings, time_min, tags, source_url, notes, created) "
                "VALUES (?,?,?,?,?,?,?)",
                (
                    title,
                    servings,
                    int(time_min) if time_min else None,
                    json.dumps([str(t) for t in tags or []], ensure_ascii=False),
                    source_url,
                    notes,
                    _now(),
                ),
            )
            rid = cur.lastrowid or 0
            self._write_parts(rid, parts, steps)
            self._db.commit()
        except BaseException:
            self._db.rollback()
            raise
        out = self.recipe(rid)
        assert out
        return out

    def recipe_update(
        self,
        recipe_id: int,
        title: str,
        ingredients: list[dict[str, Any]],
        steps: list[str] | None = None,
        servings: int = 2,
        time_min: int | None = None,
        tags: list[str] | None = None,
        source_url: str | None = None,
    ) -> Recipe:
        """Changes a saved recipe in place: id, photo, notes, rating, cook log and meal plan days stay."""
        if self.recipe(int(recipe_id)) is None:
            raise LookupError(f"No recipe #{recipe_id}.")
        title, servings, parts = self._recipe_parts(title, ingredients, servings)
        try:
            self._db.execute(
                "UPDATE recipes SET title=?, servings=?, time_min=?, tags=?, source_url=? WHERE id=?",
                (
                    title,
                    servings,
                    int(time_min) if time_min else None,
                    json.dumps([str(t) for t in tags or []], ensure_ascii=False),
                    source_url,
                    int(recipe_id),
                ),
            )
            self._db.execute("DELETE FROM recipe_ingredients WHERE recipe_id=?", (int(recipe_id),))
            self._db.execute("DELETE FROM recipe_steps WHERE recipe_id=?", (int(recipe_id),))
            self._write_parts(int(recipe_id), parts, steps)
            self._db.commit()
        except BaseException:
            self._db.rollback()
            raise
        out = self.recipe(int(recipe_id))
        assert out
        return out

    def _recipe_parts(
        self, title: str, ingredients: list[dict[str, Any]], servings: int
    ) -> tuple[str, int, list[tuple[Any, ...]]]:
        """Checked title and servings, and the ingredient rows (their products are created when new)."""
        title = _clean_name(title)
        if not ingredients:
            raise ValueError("A recipe needs ingredients.")
        servings = int(servings or 2)
        if servings < 1:
            raise ValueError("servings must be >= 1")
        parsed = []
        for ing in ingredients:
            if not isinstance(ing, dict):
                raise ValueError("ingredients must be objects {name, qty, unit, optional}")
            name = _clean_name(ing.get("name"))
            qty = _qty(ing.get("qty"))
            q, base = normalize(qty, ing.get("unit"))
            shown_qty, shown = as_written(qty, ing.get("unit"))
            kept = (None, None) if shown == base else (shown_qty, shown)
            note = str(ing["note"]) if ing.get("note") else None
            parsed.append((name, q, base, int(bool(ing.get("optional"))), note, *kept))
        rows = [(self.ensure_product(name, base).id, q, base, *more) for name, q, base, *more in parsed]
        return title, servings, rows

    def _write_parts(self, recipe_id: int, parts: list[tuple[Any, ...]], steps: list[str] | None) -> None:
        self._db.executemany(
            "INSERT INTO recipe_ingredients (recipe_id, product_id, qty, unit, optional, note, as_qty, "
            "as_unit) VALUES (?,?,?,?,?,?,?,?)",
            [(recipe_id, *p) for p in parts],
        )
        self._db.executemany(
            "INSERT INTO recipe_steps (recipe_id, n, text) VALUES (?,?,?)",
            [(recipe_id, n, str(t)) for n, t in enumerate([s for s in steps or [] if str(s).strip()], 1)],
        )

    def recipe(self, recipe_id: int) -> Recipe | None:
        row = self._db.execute(f"SELECT {self._RCOLS} FROM recipes WHERE id=?", (recipe_id,)).fetchone()
        if not row:
            return None
        r = Recipe(*row)
        r.tags = json.loads(r.tags or "[]")  # type: ignore[arg-type]
        r.ingredients = [
            Ingredient(pid, name, qty, unit, bool(opt), note, as_qty, as_unit)
            for pid, name, qty, unit, opt, note, as_qty, as_unit in self._db.execute(
                "SELECT i.product_id, p.name, i.qty, i.unit, i.optional, i.note, i.as_qty, i.as_unit "
                "FROM recipe_ingredients i "
                "JOIN products p ON p.id=i.product_id WHERE i.recipe_id=? ORDER BY i.id",
                (recipe_id,),
            )
        ]
        steps = self._db.execute("SELECT text FROM recipe_steps WHERE recipe_id=? ORDER BY n", (recipe_id,))
        r.steps = [t for (t,) in steps]
        return r

    def recipes(self) -> list[Recipe]:
        ids = [i for (i,) in self._db.execute("SELECT id FROM recipes ORDER BY title")]
        return [r for i in ids if (r := self.recipe(i)) is not None]

    def recipe_find(self, query: str | None = None) -> list[Recipe]:
        """Title, tag, ingredient or ingredient alias contains the query (all recipes when empty)."""
        recipes = self.recipes()
        q = name_key(query or "")
        if not q:
            return recipes
        sq = stem(q)
        aliases = {p.id: p.aliases for p in self.products()}

        def hit(r: Recipe) -> bool:
            names = [n for i in r.ingredients for n in (i.name, *aliases.get(i.product_id, []))]
            words = [r.title, *r.tags, *names]
            return any(q in name_key(w) or sq in name_key(w) for w in words)

        return [r for r in recipes if hit(r)]

    def resolve_recipe(self, ref: str | int) -> Recipe:
        s = str(ref).strip().lstrip("#")
        if s.isdigit() and (r := self.recipe(int(s))) is not None:
            return r
        key = name_key(s)
        recipes = self.recipes()
        r = next((r for r in recipes if name_key(r.title) == key), None)
        r = r or next((r for r in recipes if key and key in name_key(r.title)), None)
        if r is None:
            raise LookupError(f"No recipe '{s}'.")
        return r

    def recipe_delete(self, ref: str | int) -> Recipe:
        r = self.resolve_recipe(ref)
        self._db.execute("DELETE FROM recipes WHERE id=?", (r.id,))
        self._db.commit()
        self._remove_image_files(r.image)
        return r

    # ---- dish photo ----------------------------------------------------------------------------

    def _image_files(self, name: str | None) -> list[Path]:
        if not name or "/" in name or "\\" in name or not name.endswith(".jpg"):
            return []
        return [self.images_dir / name, self.images_dir / (name[:-4] + ".thumb.jpg")]

    def _remove_image_files(self, name: str | None) -> None:
        for f in self._image_files(name):
            f.unlink(missing_ok=True)

    def recipe_image_set(self, recipe_id: int, full: bytes, thumb: bytes) -> Recipe:
        """Stores the (already re-encoded) photo; the previous one's files are removed."""
        r = self.recipe(int(recipe_id))
        if r is None:
            raise LookupError(f"No recipe #{recipe_id}.")
        name = f"{r.id}-{hashlib.sha256(full).hexdigest()[:12]}.jpg"
        self.images_dir.mkdir(parents=True, exist_ok=True)
        main, small = self._image_files(name)
        for dest, data in ((main, full), (small, thumb)):
            tmp = dest.with_suffix(".part")
            tmp.write_bytes(data)
            tmp.replace(dest)
        self._db.execute("UPDATE recipes SET image=? WHERE id=?", (name, r.id))
        self._db.commit()
        if r.image != name:
            self._remove_image_files(r.image)
        out = self.recipe(r.id)
        assert out
        return out

    def recipe_image_clear(self, recipe_id: int) -> Recipe:
        r = self.recipe(int(recipe_id))
        if r is None:
            raise LookupError(f"No recipe #{recipe_id}.")
        self._db.execute("UPDATE recipes SET image=NULL WHERE id=?", (r.id,))
        self._db.commit()
        self._remove_image_files(r.image)
        r.image = None
        return r

    def recipe_image_path(self, recipe_id: int, thumb: bool = False) -> Path | None:
        """The stored photo file (thumb falls back to the full image), or None."""
        r = self.recipe(int(recipe_id))
        files = [f for f in self._image_files(r.image if r else None) if f.is_file()]
        if not files:
            return None
        return files[-1] if thumb else files[0]

    def recipe_image_move(self, src_id: int, dst_id: int) -> None:
        """Hands a recipe's photo to its replacement (import "update" re-creates the recipe)."""
        src, dst = self.recipe(int(src_id)), self.recipe(int(dst_id))
        if src is None or dst is None or not src.image:
            return
        name = f"{dst.id}-{src.image.split('-', 1)[1]}"
        for old, new in zip(self._image_files(src.image), self._image_files(name), strict=True):
            if old.is_file():
                old.replace(new)
        self._db.execute("UPDATE recipes SET image=NULL WHERE id=?", (src.id,))
        self._db.execute("UPDATE recipes SET image=? WHERE id=?", (name, dst.id))
        self._db.commit()

    # ---- cooking -------------------------------------------------------------------------------

    def staple_ids(self) -> set[int]:
        """Product ids of the configured staples (name/alias, plural-tolerant; unknown names skipped) and of
        everything marked "always there"."""
        always = {i for (i,) in self._db.execute("SELECT id FROM products WHERE always=1")}
        return always | {p.id for n in self.staples if (p := self.find_product(n)) is not None}

    # ---- similar products (families) -------------------------------------------------------------

    def set_family(self, product_ids: list[int], family: str | None) -> list[Product]:
        """Link products as similar (same family); ``None``/empty clears their family."""
        fam = " ".join((family or "").split()) or None
        ids = list(dict.fromkeys(product_ids))
        unknown = [pid for pid in ids if self.product(pid) is None]
        if unknown:
            raise LookupError(f"No product #{', #'.join(map(str, unknown))}.")
        self._db.executemany("UPDATE products SET family=? WHERE id=?", [(fam, pid) for pid in ids])
        self._db.commit()
        return [p for pid in ids if (p := self.product(pid)) is not None]

    def clear_families(self) -> int:
        """Undo all similar links. Returns how many products had a family."""
        cur = self._db.execute("UPDATE products SET family=NULL WHERE family IS NOT NULL")
        self._db.commit()
        return cur.rowcount

    def similar_of(self, product_id: int) -> list[Product]:
        """Other products in the same family."""
        p = self.product(product_id)
        if p is None or not p.family:
            return []
        rows = self._db.execute(
            f"SELECT {self._PCOLS} FROM products WHERE family=? AND id<>? ORDER BY name", (p.family, p.id)
        )
        return [self._product(r) for r in rows]

    def _similar_index(self) -> tuple[dict[int, str], dict[str, list[tuple[int, str]]]]:
        """(product id -> family, family -> stocked members [(id, name)]) in two queries."""
        fam = {
            pid: f
            for pid, f in self._db.execute(
                "SELECT id, family FROM products WHERE family IS NOT NULL AND family<>''"
            )
        }
        stocked: dict[str, list[tuple[int, str]]] = {}
        if fam:
            for pid, name in self._db.execute(
                "SELECT p.id, p.name FROM products p WHERE p.family IS NOT NULL AND p.family<>'' AND "
                "(p.always=1 OR EXISTS (SELECT 1 FROM stock s WHERE s.product_id=p.id AND s.qty>0 "
                "AND s.location<>?)) "
                "ORDER BY p.name",
                (HOUSEHOLD,),
            ):
                stocked.setdefault(fam[pid], []).append((pid, name))
        return fam, stocked

    def _coverage(
        self,
        r: Recipe,
        servings: int,
        soon: set[int],
        staples: set[int] | None = None,
        similar: tuple[dict[int, str], dict[str, list[tuple[int, str]]]] | None = None,
    ) -> Cookable:
        scale = servings / max(r.servings, 1)
        required = [i for i in r.ingredients if not i.optional]
        staples = self.staple_ids() if staples is None else staples
        family_of, stocked = self._similar_index() if similar is None else similar
        fracs: list[float] = []
        missing: list[Missing] = []
        expiring: list[str] = []
        used_staples: list[str] = []
        subs: list[dict[str, str]] = []
        untracked: list[Missing] = []
        tracked = self._tracked() if self.storage_only else None

        def substitute(ing: Ingredient) -> bool:
            fam = family_of.get(ing.product_id)
            have = [n for pid, n in stocked.get(fam, []) if pid != ing.product_id] if fam else []
            if have:
                fracs.append(1.0)  # same rule as an unconvertible unit: it is there
                subs.append({"want": ing.name, "have": have[0]})
            return bool(have)

        for ing in required:
            if ing.product_id in staples:
                if (
                    tracked is None
                ):  # salt alone says nothing about a dish when only the storage room is known
                    fracs.append(1.0)
                used_staples.append(ing.name)
                continue
            rows = self.food_stock_of(ing.product_id)
            if ing.product_id in soon:
                expiring.append(ing.name)
            if tracked is not None and not rows and ing.product_id not in tracked:
                if not substitute(ing):
                    untracked.append(Missing(ing.name, ing.qty and ing.qty * scale, ing.unit))
                continue
            if ing.qty is None:
                if rows:
                    fracs.append(1.0)
                elif not substitute(ing):
                    fracs.append(0.0)
                    missing.append(Missing(ing.name, None, ing.unit))
                continue
            need = ing.qty * scale
            same = [x for x in rows if x.unit == ing.unit]
            if rows and not same:  # stocked in another, unconvertible unit: count as there
                fracs.append(1.0)
                continue
            have = sum(x.qty for x in same)
            if have < need - 1e-9 and substitute(ing):
                continue
            fracs.append(min(1.0, have / need) if need > 0 else 1.0)
            if have < need - 1e-9:
                missing.append(Missing(ing.name, need - have, ing.unit))
        share = sum(fracs) / len(fracs) if fracs else 0.0
        bonus = min(0.3, 0.1 * len(expiring))
        c = Cookable(r, 0.0, share, missing, expiring, servings, used_staples, subs, untracked, len(fracs))
        c.score = c.known_share + bonus
        return c

    def _soon_products(self, days: int = EXPIRY_BONUS_DAYS) -> set[int]:
        return {s.product_id for s in self.expiring(days)}

    def cookable(self, servings: int | None = None, limit: int = 10) -> list[Cookable]:
        """Recipes ranked by covered share of ingredients (+ bonus for using up soon-expiring stock)."""
        soon, staples, similar = self._soon_products(), self.staple_ids(), self._similar_index()
        out = [
            self._coverage(r, servings or r.servings, soon, staples, similar)
            for r in self.recipes()
            if r.ingredients
        ]
        out.sort(key=lambda c: (-c.score, len(c.missing), len(c.untracked), c.recipe.title.lower()))
        return out[:limit]

    def coverage(self, ref: str | int, servings: int | None = None) -> Cookable:
        r = self.resolve_recipe(ref)
        return self._coverage(r, servings or r.servings, self._soon_products())

    def shop_missing(self, ref: str | int, servings: int | None = None) -> list[ShopItem]:
        c = self.coverage(ref, servings)
        need = [*c.missing, *c.untracked]
        return [self.shopping_add(m.name, m.qty, m.unit if m.qty else None, "recipe") for m in need]

    def cooked(
        self, ref: str | int, servings: int | None = None
    ) -> tuple[Recipe, list[tuple[str, float, str]]]:
        """Subtract the (scaled) ingredients from stock and log it. Returns what was used."""
        r = self.resolve_recipe(ref)
        n = int(servings or r.servings)
        scale = n / max(r.servings, 1)
        used: list[tuple[str, float, str]] = []
        touched: list[int] = []
        for ing in r.ingredients:
            if ing.qty is None:
                continue
            took = self._take(self.stock_of(ing.product_id), ing.qty * scale, ing.unit)
            if took:
                used.append((ing.name, took, ing.unit))
                touched.append(ing.product_id)
                self.track(ing.product_id)
        today = self.today().isoformat()
        self._db.execute(
            "INSERT INTO cook_log (recipe_id, date, servings, added_by_instance) VALUES (?,?,?,?)",
            (r.id, today, n, self.instance),
        )
        self._db.execute("UPDATE recipes SET last_cooked=? WHERE id=?", (today, r.id))
        self._db.commit()
        for pid in touched:
            if (p := self.product(pid)) is not None:
                self.check_min(p)
        return self.recipe(r.id) or r, used

    def cook_log(self, limit: int = 20) -> list[dict[str, Any]]:
        rows = self._db.execute(
            "SELECT c.recipe_id, r.title, c.date, c.servings, c.added_by_instance FROM cook_log c "
            "JOIN recipes r ON r.id=c.recipe_id ORDER BY c.date DESC, c.id DESC LIMIT ?",
            (limit,),
        )
        keys = ("recipe_id", "title", "date", "servings", "added_by_instance")
        return [dict(zip(keys, row, strict=True)) for row in rows]
