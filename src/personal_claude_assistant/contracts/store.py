"""contracts.db: subscriptions and contracts, dismissed suggestions, reminders already sent."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from ..util.db import connect as locked_connect

COLS = (
    "id, name, provider, category, amount_cents, currency, interval, start, min_term, notice, end_of_month,"
    " renewal, source, doc, note, cancelled_for, active, created, intent"
)


@dataclass
class Contract:
    id: int
    name: str
    provider: str = ""
    category: str = "other"
    amount_cents: int = 0
    currency: str = "EUR"
    interval: str = "monthly"
    start: str = ""
    """ISO date the contract started."""
    min_term: str = ""
    """'12 months' ('' = none)."""
    notice: str = ""
    """'3 months' ('' = no notice period: the term end is the deadline)."""
    end_of_month: bool = False
    renewal: str = "monthly"
    """none | monthly | yearly: what happens after the minimum term."""
    source: str = "manual"
    """manual | expenses | paperwork."""
    doc: str = ""
    """Linked document: 'paperwork:<letter id>' (library path in the letter) or a library path."""
    note: str = ""
    cancelled_for: str = ""
    """ISO term end you already gave notice for ('' = not cancelled)."""
    active: bool = True
    created: str = ""
    intent: str = "keep"
    """keep | cancel | unused: what the user plans (cancel / unused: cancellation letter, A07)."""

    def json(self) -> dict[str, Any]:
        return asdict(self)


class ContractStore:
    def __init__(self, path: Path) -> None:
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        self._db = locked_connect(path)
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.executescript(
            """CREATE TABLE IF NOT EXISTS contracts (
                id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, provider TEXT NOT NULL DEFAULT '',
                category TEXT NOT NULL DEFAULT 'other', amount_cents INTEGER NOT NULL DEFAULT 0,
                currency TEXT NOT NULL DEFAULT 'EUR', interval TEXT NOT NULL DEFAULT 'monthly',
                start TEXT NOT NULL DEFAULT '', min_term TEXT NOT NULL DEFAULT '',
                notice TEXT NOT NULL DEFAULT '', end_of_month INTEGER NOT NULL DEFAULT 0,
                renewal TEXT NOT NULL DEFAULT 'monthly', source TEXT NOT NULL DEFAULT 'manual',
                doc TEXT NOT NULL DEFAULT '', note TEXT NOT NULL DEFAULT '',
                cancelled_for TEXT NOT NULL DEFAULT '', active INTEGER NOT NULL DEFAULT 1,
                created TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS dismissed (key TEXT PRIMARY KEY, at TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS sent (key TEXT PRIMARY KEY, at TEXT NOT NULL);"""
        )
        if "intent" not in {r[1] for r in self._db.execute("PRAGMA table_info(contracts)")}:
            self._db.execute("ALTER TABLE contracts ADD COLUMN intent TEXT NOT NULL DEFAULT 'keep'")
        self._db.commit()

    def close(self) -> None:
        self._db.close()

    @staticmethod
    def _row(r: tuple) -> Contract:
        return Contract(
            r[0], r[1], r[2], r[3], r[4], r[5], r[6], r[7], r[8], r[9], bool(r[10]), r[11], r[12], r[13],
            r[14], r[15], bool(r[16]), r[17], r[18] or "keep",
        )  # fmt: skip

    def get(self, cid: int) -> Contract | None:
        r = self._db.execute(f"SELECT {COLS} FROM contracts WHERE id=?", (cid,)).fetchone()
        return self._row(r) if r else None

    def all(self, active_only: bool = True) -> list[Contract]:
        sql = f"SELECT {COLS} FROM contracts" + (" WHERE active=1" if active_only else "")
        return [self._row(r) for r in self._db.execute(sql + " ORDER BY name COLLATE NOCASE, id").fetchall()]

    def insert(self, c: Contract, now: datetime) -> Contract:
        cur = self._db.execute(
            "INSERT INTO contracts (name, provider, category, amount_cents, currency, interval, start,"
            " min_term, notice, end_of_month, renewal, source, doc, note, cancelled_for, active,"
            " created, intent)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (c.name, c.provider, c.category, c.amount_cents, c.currency, c.interval, c.start, c.min_term,
             c.notice, int(c.end_of_month), c.renewal, c.source, c.doc, c.note, c.cancelled_for,
             int(c.active), now.isoformat(timespec="seconds"), c.intent),
        )  # fmt: skip
        self._db.commit()
        out = self.get(int(cur.lastrowid or 0))
        assert out is not None
        return out

    def save(self, c: Contract) -> None:
        self._db.execute(
            "UPDATE contracts SET name=?, provider=?, category=?, amount_cents=?, currency=?, interval=?,"
            " start=?, min_term=?, notice=?, end_of_month=?, renewal=?, source=?, doc=?, note=?,"
            " cancelled_for=?, active=?, intent=? WHERE id=?",
            (c.name, c.provider, c.category, c.amount_cents, c.currency, c.interval, c.start, c.min_term,
             c.notice, int(c.end_of_month), c.renewal, c.source, c.doc, c.note, c.cancelled_for,
             int(c.active), c.intent, c.id),
        )  # fmt: skip
        self._db.commit()

    def delete(self, cid: int) -> bool:
        cur = self._db.execute("DELETE FROM contracts WHERE id=?", (cid,))
        self._db.commit()
        return cur.rowcount > 0

    # -- dismissed suggestions, sent reminders -------------------------------------------------
    def dismissed(self) -> set[str]:
        return {r[0] for r in self._db.execute("SELECT key FROM dismissed").fetchall()}

    def dismiss(self, key: str, now: datetime) -> None:
        self._db.execute("INSERT OR REPLACE INTO dismissed (key, at) VALUES (?,?)", (key, now.isoformat()))
        self._db.commit()

    def was_sent(self, key: str) -> bool:
        return self._db.execute("SELECT 1 FROM sent WHERE key=?", (key,)).fetchone() is not None

    def mark_sent(self, key: str, now: datetime) -> None:
        self._db.execute("INSERT OR REPLACE INTO sent (key, at) VALUES (?,?)", (key, now.isoformat()))
        self._db.commit()
