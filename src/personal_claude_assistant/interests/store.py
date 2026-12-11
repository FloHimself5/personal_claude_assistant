"""interests.db (per instance, never shared): interests, cached source events, the "shown" dedupe log,
tombstones of forgotten interests (never suggested again) and a small key/value table (source state)."""

from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path
from typing import Any

from .model import Event, Interest, clean_name, norm

_SCHEMA = """
CREATE TABLE IF NOT EXISTS interests (
  id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, kind TEXT NOT NULL, strength INTEGER NOT NULL,
  watch_for TEXT NOT NULL DEFAULT '[]', scope TEXT NOT NULL DEFAULT 'me', origin TEXT NOT NULL DEFAULT 'said',
  status TEXT NOT NULL DEFAULT 'active', muted_until TEXT, spoiler INTEGER NOT NULL DEFAULT 0,
  source_ids TEXT NOT NULL DEFAULT '{}', created REAL NOT NULL, last_signal REAL NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS events (
  key TEXT PRIMARY KEY, interest_id INTEGER NOT NULL, type TEXT NOT NULL, title TEXT NOT NULL,
  ts REAL NOT NULL,
  ext_id TEXT NOT NULL, source TEXT NOT NULL DEFAULT '', url TEXT NOT NULL DEFAULT '',
  payload TEXT NOT NULL DEFAULT '{}', found REAL NOT NULL);
CREATE INDEX IF NOT EXISTS events_interest ON events(interest_id);
CREATE TABLE IF NOT EXISTS shown (key TEXT PRIMARY KEY, day TEXT NOT NULL, ts REAL NOT NULL);
CREATE TABLE IF NOT EXISTS forgotten (name TEXT PRIMARY KEY, ts REAL NOT NULL);
CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v TEXT NOT NULL);
"""
_COLS = (
    "id, name, kind, strength, watch_for, scope, origin, status, muted_until, spoiler, source_ids, created, "
    "last_signal"
)
EDITABLE = (
    "name",
    "kind",
    "strength",
    "watch_for",
    "scope",
    "status",
    "muted_until",
    "spoiler",
    "source_ids",
)


def _interest(r: tuple[Any, ...]) -> Interest:
    return Interest(
        r[0], r[1], r[2], int(r[3]), json.loads(r[4] or "[]"), r[5], r[6], r[7], r[8], bool(r[9]),
        json.loads(r[10] or "{}"), r[11], r[12],
    )  # fmt: skip


def _event(r: tuple[Any, ...]) -> Event:
    return Event(r[1], r[2], r[3], r[4], r[5], r[6], r[7], json.loads(r[8] or "{}"))


class InterestsStore:
    def __init__(self, path: Path | str) -> None:
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(path), check_same_thread=False)
        self.db.executescript(_SCHEMA)

    def close(self) -> None:
        self.db.close()

    # -- key/value (source state, e.g. the OpenLigaDB team id cache) ------------------------------------
    def get(self, key: str) -> str | None:
        row = self.db.execute("SELECT v FROM meta WHERE k=?", (key,)).fetchone()
        return row[0] if row else None

    def set(self, key: str, value: str) -> None:
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO meta(k, v) VALUES (?,?)", (key, value))

    # -- interests ------------------------------------------------------------------------------------
    def add(
        self,
        name: str,
        kind: str,
        strength: int = 2,
        *,
        watch_for: list[str] | None = None,
        origin: str = "said",
        status: str = "active",
        spoiler: bool = False,
        source_ids: dict[str, Any] | None = None,
        scope: str = "me",
    ) -> Interest:
        """Insert, or update the existing interest of the same name (no duplicates)."""
        name = clean_name(name)
        if not name:
            raise ValueError("name required")
        old = self.find(name)
        now = time.time()
        if old is not None:
            self.update(old.id, kind=kind, strength=strength, status=status, spoiler=spoiler or old.spoiler)
            if watch_for:
                self.update(old.id, watch_for=watch_for)
            return self.get_interest(old.id)  # type: ignore[return-value]
        with self.db:
            cur = self.db.execute(
                "INSERT INTO interests(name, kind, strength, watch_for, scope, origin, status, spoiler, "
                "source_ids, created, last_signal) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (name, kind, max(1, min(3, strength)), json.dumps(watch_for or []), scope, origin, status,
                 int(spoiler), json.dumps(source_ids or {}), now, now),
            )  # fmt: skip
            self.db.execute("DELETE FROM forgotten WHERE name=?", (norm(name),))
        return self.get_interest(int(cur.lastrowid or 0))  # type: ignore[return-value]

    def get_interest(self, iid: int) -> Interest | None:
        row = self.db.execute(f"SELECT {_COLS} FROM interests WHERE id=?", (iid,)).fetchone()
        return _interest(row) if row else None

    def find(self, name: str) -> Interest | None:
        """By name (case-insensitive), else the only interest whose name contains it."""
        want = norm(name)
        rows = [_interest(r) for r in self.db.execute(f"SELECT {_COLS} FROM interests")]
        exact = [i for i in rows if norm(i.name) == want]
        if exact:
            return exact[0]
        part = [i for i in rows if want and want in norm(i.name)]
        return part[0] if len(part) == 1 else None

    def all(self) -> list[Interest]:
        q = f"SELECT {_COLS} FROM interests ORDER BY strength DESC, name COLLATE NOCASE"
        return [_interest(r) for r in self.db.execute(q)]

    def update(self, iid: int, **fields: Any) -> Interest | None:
        sets, vals = [], []
        for k, v in fields.items():
            if k not in EDITABLE:
                raise ValueError(f"not editable: {k}")
            if k in ("watch_for", "source_ids"):
                v = json.dumps(v)
            elif k == "spoiler":
                v = int(bool(v))
            elif k == "strength":
                v = max(1, min(3, int(v)))
            elif k == "name":
                v = clean_name(v)
            sets.append(f"{k}=?")
            vals.append(v)
        if sets:
            with self.db:
                self.db.execute(f"UPDATE interests SET {', '.join(sets)} WHERE id=?", (*vals, iid))
        return self.get_interest(iid)

    def forget(self, iid: int) -> Interest | None:
        """Delete the row and its cached events at once; keep a tombstone of the name."""
        it = self.get_interest(iid)
        if it is None:
            return None
        with self.db:
            self.db.execute("DELETE FROM interests WHERE id=?", (iid,))
            self.db.execute("DELETE FROM events WHERE interest_id=?", (iid,))
            self.db.execute("DELETE FROM shown WHERE key LIKE ?", (f"{iid}|%",))
            self.db.execute(
                "INSERT OR REPLACE INTO forgotten(name, ts) VALUES (?,?)", (norm(it.name), time.time())
            )
        return it

    def was_forgotten(self, name: str) -> bool:
        return self.db.execute("SELECT 1 FROM forgotten WHERE name=?", (norm(name),)).fetchone() is not None

    # -- events + dedupe ----------------------------------------------------------------------------------
    def put_events(self, events: list[Event]) -> int:
        """Store new events (a known key keeps its first sighting, the title/payload are refreshed)."""
        now, new = time.time(), 0
        with self.db:
            for e in events:
                cur = self.db.execute(
                    "UPDATE events SET title=?, ts=?, url=?, payload=? WHERE key=?",
                    (e.title, e.ts, e.url, json.dumps(e.payload), e.key),
                )
                if cur.rowcount:
                    continue
                self.db.execute(
                    "INSERT INTO events(key, interest_id, type, title, ts, ext_id, source, url, payload, "
                    "found) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?)",
                    (e.key, e.interest_id, e.type, e.title, e.ts, e.ext_id, e.source, e.url,
                     json.dumps(e.payload), now),
                )  # fmt: skip
                new += 1
        return new

    def events(self, interest_id: int | None = None) -> list[Event]:
        q = "SELECT key, interest_id, type, title, ts, ext_id, source, url, payload FROM events"
        rows = (
            self.db.execute(q + " WHERE interest_id=?", (interest_id,))
            if interest_id is not None
            else self.db.execute(q)
        )
        return [_event(r) for r in rows]

    def shown_day(self, key: str) -> str | None:
        row = self.db.execute("SELECT day FROM shown WHERE key=?", (key,)).fetchone()
        return row[0] if row else None

    def mark_shown(self, keys: list[str], day: str) -> None:
        with self.db:
            for k in keys:
                self.db.execute(
                    "INSERT OR IGNORE INTO shown(key, day, ts) VALUES (?,?,?)", (k, day, time.time())
                )

    def purge(self, days: int, now: float | None = None) -> None:
        """Drop shown keys and events older than `days` (the dedupe window)."""
        cut = (now or time.time()) - days * 86400
        with self.db:
            self.db.execute("DELETE FROM shown WHERE ts < ?", (cut,))
            self.db.execute("DELETE FROM events WHERE ts < ? AND found < ?", (cut, cut))
