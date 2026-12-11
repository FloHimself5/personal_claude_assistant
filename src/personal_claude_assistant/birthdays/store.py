"""Local store: birthdays (name + date only, synced from the phone) and gift ideas. Nothing is sent out."""

from __future__ import annotations

import re
import sqlite3
import time
from contextlib import closing
from datetime import date
from pathlib import Path
from typing import Any

_ISO = re.compile(r"^(\d{4})-(\d{1,2})-(\d{1,2})")
_NOYEAR = re.compile(r"^--(\d{1,2})-(\d{1,2})$")


def parse_birthday(raw: str) -> tuple[int, int, int | None] | None:
    """Phone date text ("1990-05-12", "--05-12") -> (month, day, year or None); None when unreadable."""
    raw = (raw or "").strip()
    if m := _NOYEAR.match(raw):
        month, day, year = int(m[1]), int(m[2]), None
    elif m := _ISO.match(raw):
        month, day, year = int(m[2]), int(m[3]), int(m[1])
        if year < 1900:
            year = None
    else:
        return None
    try:
        date(2000, month, day)  # 2000 is a leap year: 29 Feb is fine
    except ValueError:
        return None
    return month, day, year


def key(name: str) -> str:
    return " ".join(name.casefold().split())


def matches(k: str, stored: str) -> bool:
    """Same person: equal names, or the shorter is a whole-word prefix of the longer, or one word of it."""
    if not k or not stored:
        return False
    if k == stored or k.startswith(stored + " ") or stored.startswith(k + " "):
        return True
    return (" " not in k and k in stored.split()) or (" " not in stored and stored in k.split())


def next_occurrence(month: int, day: int, today: date) -> date:
    """The next date (today counts) of this birthday; 29 Feb falls on 28 Feb in common years."""
    for y in (today.year, today.year + 1):
        try:
            d = date(y, month, day)
        except ValueError:
            d = date(y, 2, 28)
        if d >= today:
            return d
    raise AssertionError("unreachable")


class BirthdayStore:
    def __init__(self, path: Path, clock=time.time) -> None:
        self.path, self.clock = path, clock
        path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._conn()) as c:
            c.executescript(
                "CREATE TABLE IF NOT EXISTS people("
                "key TEXT PRIMARY KEY, name TEXT, month INT, day INT, year INT);"
                "CREATE TABLE IF NOT EXISTS gifts(id INTEGER PRIMARY KEY AUTOINCREMENT, key TEXT, name TEXT,"
                " idea TEXT, created REAL);"
                "CREATE TABLE IF NOT EXISTS sent(k TEXT PRIMARY KEY);"
                "CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT);"
            )
            c.commit()

    def _conn(self) -> sqlite3.Connection:
        c = sqlite3.connect(self.path)
        c.row_factory = sqlite3.Row
        return c

    # -- birthdays ---------------------------------------------------------------------------
    def replace_people(self, people: list[tuple[str, int, int, int | None]]) -> int:
        with closing(self._conn()) as c:
            c.execute("DELETE FROM people")
            c.executemany(
                "INSERT OR REPLACE INTO people VALUES(?,?,?,?,?)",
                [(key(n), n, m, d, y) for n, m, d, y in people if n.strip()],
            )
            c.execute("INSERT OR REPLACE INTO meta VALUES('synced', ?)", (str(self.clock()),))
            c.commit()
        return len(people)

    def synced_at(self) -> float | None:
        with closing(self._conn()) as c:
            r = c.execute("SELECT v FROM meta WHERE k='synced'").fetchone()
        return float(r["v"]) if r else None

    def people(self) -> list[dict[str, Any]]:
        with closing(self._conn()) as c:
            return [dict(r) for r in c.execute("SELECT * FROM people ORDER BY name")]

    # -- gift ideas --------------------------------------------------------------------------
    def add_gift(self, name: str, idea: str) -> int:
        with closing(self._conn()) as c:
            cur = c.execute(
                "INSERT INTO gifts(key, name, idea, created) VALUES(?,?,?,?)",
                (key(name), name.strip(), idea.strip(), self.clock()),
            )
            c.commit()
            return int(cur.lastrowid or 0)

    def gifts(self, name: str) -> list[dict[str, Any]]:
        k = key(name)
        with closing(self._conn()) as c:
            rows = c.execute("SELECT * FROM gifts ORDER BY id").fetchall()
        return [dict(r) for r in rows if matches(k, r["key"])]

    # -- reminder bookkeeping ----------------------------------------------------------------
    def was_sent(self, k: str) -> bool:
        with closing(self._conn()) as c:
            return c.execute("SELECT 1 FROM sent WHERE k=?", (k,)).fetchone() is not None

    def mark_sent(self, k: str) -> None:
        with closing(self._conn()) as c:
            c.execute("INSERT OR IGNORE INTO sent VALUES(?)", (k,))
            c.commit()
