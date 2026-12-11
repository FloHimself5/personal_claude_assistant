# ruff: noqa: E501
"""SQLite store of named checklists. One class, two databases: the instance's own ``lists.db`` (private lists)
and the share point's ``<root>/shared/us/lists.db`` (lists shared with the partner). Every row records who
added / ticked it, so a shared list shows both sides. Private lists are never written to the shared db."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ..util.db import connect

MAX_TEXT = 300
MAX_NAME = 60
_SCHEMA = (
    "CREATE TABLE IF NOT EXISTS lists (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, "
    "emoji TEXT NOT NULL DEFAULT '', archived INTEGER NOT NULL DEFAULT 0, owner TEXT NOT NULL, "
    "created_at TEXT NOT NULL)",
    "CREATE TABLE IF NOT EXISTS items (id INTEGER PRIMARY KEY AUTOINCREMENT, "
    "list_id INTEGER NOT NULL, text TEXT NOT NULL, "
    "done INTEGER NOT NULL DEFAULT 0, position INTEGER NOT NULL, added_by TEXT NOT NULL, "
    "done_by TEXT, done_at TEXT, created_at TEXT NOT NULL, client_id TEXT)",
    "CREATE UNIQUE INDEX IF NOT EXISTS items_client ON items(client_id) WHERE client_id IS NOT NULL",
    "CREATE INDEX IF NOT EXISTS items_list ON items(list_id, position)",
)
_NOISE = re.compile(r"[^\w\s]", re.U)
_ARTICLE = re.compile(r"^(?:the|my|our|die|der|das|meine|unsere|mein)\s+", re.I)
_SUFFIX = re.compile(r"(?:\s+|(?<=\w{3}))(?:checkliste|checklist|liste|list)$", re.I)


def norm(s: str) -> str:
    """Comparison form of a list or item name: case, accents, punctuation, articles and a trailing
    "list"/"Liste" do not matter."""
    s = unicodedata.normalize("NFKD", s.casefold().replace("ß", "ss"))
    s = "".join(c for c in s if not unicodedata.combining(c))
    s = " ".join(_NOISE.sub(" ", s).split())
    s = _ARTICLE.sub("", s)
    return _SUFFIX.sub("", s).strip()


def clean_text(value: str, limit: int = MAX_TEXT) -> str:
    value = " ".join(str(value).split())[:limit]
    if not value:
        raise ValueError("Empty text.")
    return value


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


@dataclass
class Item:
    id: int
    list_id: int
    text: str
    done: bool
    position: int
    added_by: str
    done_by: str | None
    done_at: str | None

    def as_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d.pop("list_id")
        return d


@dataclass
class ListRow:
    id: int
    name: str
    emoji: str
    archived: bool
    owner: str
    created_at: str


_ICOLS = "id, list_id, text, done, position, added_by, done_by, done_at"
_LCOLS = "id, name, emoji, archived, owner, created_at"


def _item(r: Any) -> Item:
    return Item(r[0], r[1], r[2], bool(r[3]), r[4], r[5], r[6], r[7])


def _list(r: Any) -> ListRow:
    return ListRow(r[0], r[1], r[2], bool(r[3]), r[4], r[5])


class ListStore:
    def __init__(self, path: Path | str, me: str) -> None:
        self.me = me
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._db = connect(str(path), timeout=5)
        self._db.execute("PRAGMA busy_timeout=5000")
        if str(path) != ":memory:":
            self._db.execute("PRAGMA journal_mode=WAL")
        for stmt in _SCHEMA:
            self._db.execute(stmt)
        self._db.commit()

    def close(self) -> None:
        self._db.close()

    # -- lists ---------------------------------------------------------------------------------
    def lists(self, archived: bool = False) -> list[ListRow]:
        rows = self._db.execute(
            f"SELECT {_LCOLS} FROM lists WHERE archived = ? ORDER BY id", (int(archived),)
        ).fetchall()
        return [_list(r) for r in rows]

    def get(self, list_id: int) -> ListRow | None:
        r = self._db.execute(f"SELECT {_LCOLS} FROM lists WHERE id = ?", (list_id,)).fetchone()
        return _list(r) if r else None

    def find(self, name: str) -> ListRow | None:
        """A list by normalised name; active lists win over archived ones."""
        n = norm(name)
        if not n:
            return None
        rows = self._db.execute(f"SELECT {_LCOLS} FROM lists ORDER BY archived, id").fetchall()
        return next((_list(r) for r in rows if norm(r[1]) == n), None)

    def create(self, name: str, emoji: str = "", owner: str | None = None) -> ListRow:
        name = clean_text(name, MAX_NAME)
        cur = self._db.execute(
            "INSERT INTO lists (name, emoji, owner, created_at) VALUES (?, ?, ?, ?)",
            (name, emoji.strip()[:8], owner or self.me, _now()),
        )
        self._db.commit()
        return self.get(cur.lastrowid)  # type: ignore[return-value]

    def update(
        self, list_id: int, *, name: str | None = None, emoji: str | None = None, archived: bool | None = None
    ) -> bool:
        if self.get(list_id) is None:
            return False
        if name is not None:
            self._db.execute("UPDATE lists SET name = ? WHERE id = ?", (clean_text(name, MAX_NAME), list_id))
        if emoji is not None:
            self._db.execute("UPDATE lists SET emoji = ? WHERE id = ?", (emoji.strip()[:8], list_id))
        if archived is not None:
            self._db.execute("UPDATE lists SET archived = ? WHERE id = ?", (int(archived), list_id))
        self._db.commit()
        return True

    def delete(self, list_id: int) -> bool:
        self._db.execute("DELETE FROM items WHERE list_id = ?", (list_id,))
        cur = self._db.execute("DELETE FROM lists WHERE id = ?", (list_id,))
        self._db.commit()
        return cur.rowcount > 0

    def counts(self, list_id: int) -> tuple[int, int]:
        """(total, done)."""
        r = self._db.execute(
            "SELECT COUNT(*), COALESCE(SUM(done), 0) FROM items WHERE list_id = ?", (list_id,)
        ).fetchone()
        return int(r[0]), int(r[1])

    # -- items ---------------------------------------------------------------------------------
    def items(self, list_id: int) -> list[Item]:
        rows = self._db.execute(
            f"SELECT {_ICOLS} FROM items WHERE list_id = ? ORDER BY position, id", (list_id,)
        ).fetchall()
        return [_item(r) for r in rows]

    def item(self, list_id: int, item_id: int) -> Item | None:
        r = self._db.execute(
            f"SELECT {_ICOLS} FROM items WHERE list_id = ? AND id = ?", (list_id, item_id)
        ).fetchone()
        return _item(r) if r else None

    def add(self, list_id: int, text: str, by: str | None = None, client_id: str | None = None) -> Item:
        """Append an item; a repeated ``client_id`` returns the item it created the first time."""
        text = clean_text(text)
        if client_id:
            r = self._db.execute(f"SELECT {_ICOLS} FROM items WHERE client_id = ?", (client_id,)).fetchone()
            if r:
                return _item(r)
        pos = self._db.execute(
            "SELECT COALESCE(MAX(position), 0) + 1 FROM items WHERE list_id = ?", (list_id,)
        ).fetchone()[0]
        cur = self._db.execute(
            "INSERT INTO items (list_id, text, position, added_by, created_at, client_id) VALUES (?,?,?,?,?,?)",
            (list_id, text, pos, by or self.me, _now(), client_id or None),
        )
        self._db.commit()
        return self.item(list_id, cur.lastrowid)  # type: ignore[arg-type, return-value]

    def by_client(self, list_id: int, client_id: str) -> Item | None:
        r = self._db.execute(
            f"SELECT {_ICOLS} FROM items WHERE list_id = ? AND client_id = ?", (list_id, client_id)
        ).fetchone()
        return _item(r) if r else None

    def find_item(self, list_id: int, query: str) -> Item | None:
        """An item by normalised text: exact first, else the one item containing the query."""
        n = norm(query)
        if not n:
            return None
        rows = self.items(list_id)
        exact = [i for i in rows if norm(i.text) == n]
        if exact:
            return exact[0]
        part = [i for i in rows if n in norm(i.text)]
        return part[0] if len(part) == 1 else None

    def set_done(self, list_id: int, item_id: int, done: bool, by: str | None = None) -> bool:
        cur = self._db.execute(
            "UPDATE items SET done = ?, done_by = ?, done_at = ? WHERE list_id = ? AND id = ?",
            (int(done), (by or self.me) if done else None, _now() if done else None, list_id, item_id),
        )
        self._db.commit()
        return cur.rowcount > 0

    def set_text(self, list_id: int, item_id: int, text: str) -> bool:
        cur = self._db.execute(
            "UPDATE items SET text = ? WHERE list_id = ? AND id = ?", (clean_text(text), list_id, item_id)
        )
        self._db.commit()
        return cur.rowcount > 0

    def remove(self, list_id: int, item_id: int) -> bool:
        cur = self._db.execute("DELETE FROM items WHERE list_id = ? AND id = ?", (list_id, item_id))
        self._db.commit()
        return cur.rowcount > 0

    def reorder(self, list_id: int, order: list[int]) -> None:
        """Positions follow ``order``; items it does not mention keep their relative order after it."""
        known = [i.id for i in self.items(list_id)]
        seq = [i for i in dict.fromkeys(order) if i in known]
        seq += [i for i in known if i not in seq]
        for pos, iid in enumerate(seq, 1):
            self._db.execute("UPDATE items SET position = ? WHERE id = ?", (pos, iid))
        self._db.commit()

    # -- moving a list between databases (share / unshare) -------------------------------------
    def copy_to(self, list_id: int, other: ListStore) -> ListRow:
        """Copy a list with all items (authorship, ticks) into ``other``; returns the new list there."""
        src = self.get(list_id)
        if src is None:
            raise KeyError(list_id)
        new = other.create(src.name, src.emoji, owner=src.owner)
        if src.archived:
            other.update(new.id, archived=True)
        for it in self.items(list_id):
            n = other.add(new.id, it.text, by=it.added_by)
            if it.done:
                other.set_done(new.id, n.id, True, by=it.done_by)
                other._db.execute("UPDATE items SET done_at = ? WHERE id = ?", (it.done_at, n.id))
                other._db.commit()
        return new
