"""lidl.db (0600, instance data dir): raw receipts, the kitchen review list, learned item names, state."""

from __future__ import annotations

import json
import os
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .parse import Item, Receipt

_SCHEMA = """
CREATE TABLE IF NOT EXISTS receipts (
    id TEXT PRIMARY KEY, date TEXT NOT NULL, store TEXT NOT NULL, total_cents INTEGER NOT NULL,
    items TEXT NOT NULL, imported_at TEXT NOT NULL, expense TEXT NOT NULL DEFAULT 'pending');
CREATE TABLE IF NOT EXISTS review (
    id INTEGER PRIMARY KEY, receipt_id TEXT NOT NULL, name TEXT NOT NULL, qty REAL, unit TEXT,
    price_cents INTEGER, added TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS item_map (key TEXT PRIMARY KEY, product TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS prices (
    receipt_id TEXT NOT NULL, line INTEGER NOT NULL, date TEXT NOT NULL, product TEXT NOT NULL,
    per_base REAL NOT NULL, base TEXT NOT NULL, price_cents INTEGER NOT NULL, PRIMARY KEY (receipt_id, line));
CREATE INDEX IF NOT EXISTS prices_product ON prices (product, date);
CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v TEXT NOT NULL);
"""


def name_key(name: str) -> str:
    return " ".join(name.casefold().split())


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


class LidlStore:
    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.exists():
            os.close(os.open(path, os.O_WRONLY | os.O_CREAT, 0o600))
        os.chmod(path, 0o600)
        self._db = sqlite3.connect(path, check_same_thread=False)
        self._db.executescript(_SCHEMA)
        self._db.commit()

    def close(self) -> None:
        self._db.close()

    # -- receipts ----------------------------------------------------------------------------------
    def has(self, receipt_id: str) -> bool:
        return self._db.execute("SELECT 1 FROM receipts WHERE id=?", (receipt_id,)).fetchone() is not None

    def add(self, r: Receipt, expense: str = "pending") -> bool:
        """Insert once; False when this receipt id is already stored (idempotency)."""
        cur = self._db.execute(
            "INSERT OR IGNORE INTO receipts (id, date, store, total_cents, items, imported_at, expense) "
            "VALUES (?,?,?,?,?,?,?)",
            (r.id, r.date, r.store, r.total_cents, json.dumps(r.items_json()), _now(), expense),
        )
        self._db.commit()
        return cur.rowcount == 1

    def receipt(self, receipt_id: str) -> Receipt | None:
        row = self._db.execute(
            "SELECT id, date, store, total_cents, items FROM receipts WHERE id=?", (receipt_id,)
        ).fetchone()
        if row is None:
            return None
        return Receipt(row[0], row[1], row[2], row[3], [Item(**i) for i in json.loads(row[4])])

    def count(self) -> int:
        return int(self._db.execute("SELECT COUNT(*) FROM receipts").fetchone()[0])

    def latest_date(self) -> str | None:
        row = self._db.execute("SELECT MAX(date) FROM receipts").fetchone()
        return row[0] if row else None

    def expense_status(self, receipt_id: str) -> str | None:
        row = self._db.execute("SELECT expense FROM receipts WHERE id=?", (receipt_id,)).fetchone()
        return row[0] if row else None

    def set_expense(self, receipt_id: str, status: str) -> None:
        self._db.execute("UPDATE receipts SET expense=? WHERE id=?", (status, receipt_id))
        self._db.commit()

    def with_expense(self, *status: str) -> list[str]:
        marks = ",".join("?" * len(status))
        rows = self._db.execute(
            f"SELECT id FROM receipts WHERE expense IN ({marks}) ORDER BY date, id", status
        )
        return [r[0] for r in rows]

    # -- kitchen review list -----------------------------------------------------------------------
    def review_add(self, receipt_id: str, it: Item) -> None:
        self._db.execute(
            "INSERT INTO review (receipt_id, name, qty, unit, price_cents, added) VALUES (?,?,?,?,?,?)",
            (receipt_id, it.name, it.qty, it.unit, it.price_cents, _now()),
        )
        self._db.commit()

    def review(self) -> list[dict[str, Any]]:
        rows = self._db.execute("SELECT id, receipt_id, name, qty, unit FROM review ORDER BY id")
        return [{"id": r[0], "receipt_id": r[1], "name": r[2], "qty": r[3], "unit": r[4]} for r in rows]

    def review_groups(self) -> list[dict[str, Any]]:
        """Open review lines grouped by receipt name: [{name, count, qty, unit}], most frequent first."""
        groups: dict[str, dict[str, Any]] = {}
        for r in self.review():
            g = groups.setdefault(
                name_key(r["name"]), {"name": r["name"], "count": 0, "qty": 0.0, "unit": r["unit"]}
            )
            g["count"] += 1
            g["qty"] += r["qty"] or 1
        return sorted(groups.values(), key=lambda g: (-g["count"], g["name"].casefold()))

    def mappings(self) -> list[dict[str, str]]:
        rows = self._db.execute("SELECT key, product FROM item_map ORDER BY key")
        return [{"name": r[0], "product": r[1]} for r in rows]

    def review_delete(self, row_id: int) -> None:
        self._db.execute("DELETE FROM review WHERE id=?", (row_id,))
        self._db.commit()

    def review_take(self, name: str) -> list[dict[str, Any]]:
        """Remove and return the open review lines with this (case-insensitive) name."""
        hits = [r for r in self.review() if name_key(r["name"]) == name_key(name)]
        self._db.executemany("DELETE FROM review WHERE id=?", [(r["id"],) for r in hits])
        self._db.commit()
        return hits

    # -- learned names (lidl name -> kitchen product; "" = ignore) -----------------------------------
    def mapped(self, name: str) -> str | None:
        row = self._db.execute("SELECT product FROM item_map WHERE key=?", (name_key(name),)).fetchone()
        return row[0] if row else None

    def map(self, name: str, product: str) -> None:
        self._db.execute(
            "INSERT OR REPLACE INTO item_map (key, product) VALUES (?,?)", (name_key(name), product)
        )
        self._db.commit()

    def clear(self) -> None:
        for t in ("receipts", "review", "item_map", "prices", "meta"):
            self._db.execute(f"DELETE FROM {t}")  # noqa: S608 - fixed table names
        self._db.commit()
        self._db.execute("VACUUM")

    # -- unit prices (lidl/prices.py) ------------------------------------------------------------------
    def price_add(
        self, receipt_id: str, line: int, day: str, product: str, per_base: float, base: str, cents: int
    ) -> None:
        self._db.execute(
            "INSERT OR REPLACE INTO prices VALUES (?,?,?,?,?,?,?)",
            (receipt_id, line, day, product, per_base, base, cents),
        )
        self._db.commit()

    def price_products(self) -> list[str]:
        return [r[0] for r in self._db.execute("SELECT DISTINCT product FROM prices ORDER BY product")]

    def price_bases(self, product: str) -> list[str]:
        rows = self._db.execute(
            "SELECT base FROM prices WHERE product=? GROUP BY base ORDER BY COUNT(*) DESC", (product,)
        )
        return [r[0] for r in rows]

    def price_rows(self, product: str, base: str) -> list[tuple[str, float]]:
        """[(date, cents per base unit)] oldest first."""
        rows = self._db.execute(
            "SELECT date, per_base FROM prices WHERE product=? AND base=? ORDER BY date, receipt_id, line",
            (product, base),
        )
        return [(r[0], r[1]) for r in rows]

    def receipt_ids(self) -> list[str]:
        return [r[0] for r in self._db.execute("SELECT id FROM receipts ORDER BY date, id")]

    # -- state ---------------------------------------------------------------------------------------
    def meta(self, k: str) -> str | None:
        row = self._db.execute("SELECT v FROM meta WHERE k=?", (k,)).fetchone()
        return row[0] if row else None

    def set_meta(self, k: str, v: str | None) -> None:
        if v is None:
            self._db.execute("DELETE FROM meta WHERE k=?", (k,))
        else:
            self._db.execute("INSERT OR REPLACE INTO meta (k, v) VALUES (?,?)", (k, v))
        self._db.commit()
