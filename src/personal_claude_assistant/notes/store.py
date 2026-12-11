"""Local notes + journal store (notes.db, per instance, never sent anywhere). One table for both kinds,
an FTS5 index over text and tags (kept in step by hand), and a tiny key/value table for the journal prompt."""

from __future__ import annotations

import re
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import Any

TAG_RX = re.compile(r"(?<![\w#])#([\w-]{1,30})", re.UNICODE)
MAX_TEXT = 4000
NOTE, JOURNAL = "note", "journal"


@dataclass
class Note:
    id: int
    ts: float
    text: str
    tags: list[str]
    pinned: bool
    kind: str
    day: str  # YYYY-MM-DD (the journal day, or the day the note was written)

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id, "ts": self.ts, "text": self.text, "tags": self.tags,
            "pinned": self.pinned, "kind": self.kind, "day": self.day,
        }  # fmt: skip


def extract_tags(text: str) -> list[str]:
    seen: list[str] = []
    for m in TAG_RX.finditer(text):
        t = m.group(1).lower()
        if t not in seen:
            seen.append(t)
    return seen


def fts_query(q: str) -> str:
    """Free text -> a safe FTS5 query: every word a quoted prefix term (AND)."""
    words = re.findall(r"[\w-]+", q, re.UNICODE)
    return " ".join(f'"{w}"*' for w in words[:12])


_SCHEMA = """
CREATE TABLE IF NOT EXISTS notes (
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, text TEXT NOT NULL, tags TEXT NOT NULL DEFAULT '',
  pinned INTEGER NOT NULL DEFAULT 0, kind TEXT NOT NULL DEFAULT 'note', day TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS notes_day ON notes(kind, day);
CREATE VIRTUAL TABLE IF NOT EXISTS notes_fts USING fts5(text, tags, tokenize='unicode61 remove_diacritics 2');
CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v TEXT NOT NULL);
"""
_COLS = ("id", "ts", "text", "tags", "pinned", "kind", "day")
_SEL = ", ".join(_COLS)


def _row(r: tuple[Any, ...]) -> Note:
    return Note(r[0], r[1], r[2], [t for t in r[3].split(",") if t], bool(r[4]), r[5], r[6])


class NotesStore:
    def __init__(self, path: Path | str) -> None:
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(path), check_same_thread=False)
        self.db.executescript(_SCHEMA)

    def close(self) -> None:
        self.db.close()

    # -- writes ------------------------------------------------------------------------------
    def _index(self, n_id: int, text: str, tags: list[str]) -> None:
        self.db.execute("DELETE FROM notes_fts WHERE rowid=?", (n_id,))
        self.db.execute(
            "INSERT INTO notes_fts(rowid, text, tags) VALUES (?,?,?)", (n_id, text, " ".join(tags))
        )

    def add(self, text: str, ts: float, day: str, kind: str = NOTE) -> Note:
        text = text.strip()[:MAX_TEXT]
        tags = extract_tags(text)
        with self.db:
            cur = self.db.execute(
                "INSERT INTO notes(ts, text, tags, kind, day) VALUES (?,?,?,?,?)",
                (ts, text, ",".join(tags), kind, day),
            )
            n_id = int(cur.lastrowid or 0)
            self._index(n_id, text, tags)
        return Note(n_id, ts, text, tags, False, kind, day)

    def journal_set(self, day: str, text: str, ts: float, append: bool = True) -> Note:
        """That day's journal entry; a second answer is appended on a new line."""
        text = text.strip()
        cur = self.journal(day)
        if cur is None:
            return self.add(text, ts, day, JOURNAL)
        new = (f"{cur.text}\n{text}" if append else text)[:MAX_TEXT]
        tags = extract_tags(new)
        with self.db:
            self.db.execute(
                "UPDATE notes SET text=?, tags=?, ts=? WHERE id=?", (new, ",".join(tags), ts, cur.id)
            )
            self._index(cur.id, new, tags)
        return Note(cur.id, ts, new, tags, False, JOURNAL, day)

    def pin(self, n_id: int, pinned: bool) -> bool:
        with self.db:
            return self.db.execute("UPDATE notes SET pinned=? WHERE id=?", (int(pinned), n_id)).rowcount > 0

    def update_text(self, n_id: int, text: str) -> Note | None:
        """Replace a note's text (tags re-read, index refreshed); `ts` stays, so the order holds."""
        tags = extract_tags(text)
        with self.db:
            if not self.db.execute(
                "UPDATE notes SET text=?, tags=? WHERE id=?", (text, ",".join(tags), n_id)
            ).rowcount:
                return None
            self._index(n_id, text, tags)
        return self.get(n_id)

    def delete(self, n_id: int) -> bool:
        with self.db:
            self.db.execute("DELETE FROM notes_fts WHERE rowid=?", (n_id,))
            return self.db.execute("DELETE FROM notes WHERE id=?", (n_id,)).rowcount > 0

    # -- reads -------------------------------------------------------------------------------
    def get(self, n_id: int) -> Note | None:
        with closing(self.db.execute(f"SELECT {_SEL} FROM notes WHERE id=?", (n_id,))) as c:
            r = c.fetchone()
        return _row(r) if r else None

    def journal(self, day: str) -> Note | None:
        sql = f"SELECT {_SEL} FROM notes WHERE kind='journal' AND day=?"
        with closing(self.db.execute(sql, (day,))) as c:
            r = c.fetchone()
        return _row(r) if r else None

    def journal_days(self, limit: int = 60) -> list[Note]:
        sql = f"SELECT {_SEL} FROM notes WHERE kind='journal' ORDER BY day DESC LIMIT ?"
        with closing(self.db.execute(sql, (limit,))) as c:
            return [_row(r) for r in c.fetchall()]

    def list(self, tag: str = "", limit: int = 100) -> list[Note]:
        """Notes (not journal): pinned first, then newest."""
        sql, args = f"SELECT {_SEL} FROM notes WHERE kind='note'", []
        if tag:
            sql += " AND (',' || tags || ',') LIKE ?"
            args.append(f"%,{tag.lstrip('#').lower()},%")
        sql += " ORDER BY pinned DESC, ts DESC, id DESC LIMIT ?"
        with closing(self.db.execute(sql, (*args, limit))) as c:
            return [_row(r) for r in c.fetchall()]

    def search(self, q: str, limit: int = 20, kind: str = "") -> list[Note]:
        fq = fts_query(q)
        if not fq:
            return []
        sql = (
            f"SELECT {', '.join('n.' + c for c in _COLS)} FROM notes_fts f "
            "JOIN notes n ON n.id = f.rowid WHERE notes_fts MATCH ?"
        )
        args: list[Any] = [fq]
        if kind:
            sql += " AND n.kind=?"
            args.append(kind)
        sql += " ORDER BY n.pinned DESC, rank LIMIT ?"
        with closing(self.db.execute(sql, (*args, limit))) as c:
            return [_row(r) for r in c.fetchall()]

    # -- meta (journal prompt state) ---------------------------------------------------------
    def meta(self, k: str) -> str:
        with closing(self.db.execute("SELECT v FROM meta WHERE k=?", (k,))) as c:
            r = c.fetchone()
        return r[0] if r else ""

    def set_meta(self, k: str, v: str) -> None:
        with self.db:
            self.db.execute(
                "INSERT INTO meta(k,v) VALUES (?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v", (k, v)
            )
