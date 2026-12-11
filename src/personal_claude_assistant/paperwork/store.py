"""paperwork.db: pending drafts (fields + scanned files), filed letters, their deadlines, reminders sent."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from ..util.db import connect as locked_connect
from .schema import Deadline, Fields, fields_from_json


@dataclass
class Draft:
    id: str
    created: str
    fields: Fields
    files: list[str]
    """Absolute paths of the scanned files (PDF and/or page images) in the pending folder."""
    origin: str

    def json(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "created": self.created,
            "origin": self.origin,
            "pages": len([f for f in self.files if not f.lower().endswith(".pdf")]) or None,
            "has_pdf": any(f.lower().endswith(".pdf") for f in self.files),
            "fields": self.fields.json(),
        }


@dataclass
class Letter:
    id: int
    created: str
    path: str
    """Relative to the library root."""
    library_id: int | None
    fields: Fields
    action_done: bool = False

    def json(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "created": self.created,
            "path": self.path,
            "library_id": self.library_id,
            "action_done": self.action_done,
            "fields": self.fields.json(),
        }

    def line(self) -> str:
        f = self.fields
        amount = f" · {f.amount:.2f} {f.currency}" if f.amount is not None else ""
        return f"#{self.id} {f.date or '?'} {f.sender or 'Unknown'} ({f.type}){amount}"


class PaperworkStore:
    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self._db = locked_connect(path)
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.executescript(
            """CREATE TABLE IF NOT EXISTS drafts (
                id TEXT PRIMARY KEY, created TEXT NOT NULL, fields TEXT NOT NULL, files TEXT NOT NULL,
                origin TEXT NOT NULL DEFAULT '');
            CREATE TABLE IF NOT EXISTS letters (
                id INTEGER PRIMARY KEY AUTOINCREMENT, created TEXT NOT NULL, path TEXT NOT NULL,
                library_id INTEGER NULL, sender TEXT NOT NULL, type TEXT NOT NULL, date TEXT NOT NULL,
                fields TEXT NOT NULL, action_done INTEGER NOT NULL DEFAULT 0);
            CREATE TABLE IF NOT EXISTS deadlines (
                id INTEGER PRIMARY KEY AUTOINCREMENT, letter_id INTEGER NOT NULL, due TEXT NOT NULL,
                what TEXT NOT NULL, done INTEGER NOT NULL DEFAULT 0);
            CREATE INDEX IF NOT EXISTS deadlines_due ON deadlines (due);
            CREATE TABLE IF NOT EXISTS sent (key TEXT PRIMARY KEY, at TEXT NOT NULL);"""
        )
        self._db.commit()

    def close(self) -> None:
        self._db.close()

    # -- drafts ---------------------------------------------------------------------------------
    def put_draft(self, d: Draft) -> None:
        self._db.execute(
            "INSERT OR REPLACE INTO drafts (id, created, fields, files, origin) VALUES (?,?,?,?,?)",
            (d.id, d.created, json.dumps(d.fields.json()), json.dumps(d.files), d.origin),
        )
        self._db.commit()

    def draft(self, did: str) -> Draft | None:
        r = self._db.execute(
            "SELECT id, created, fields, files, origin FROM drafts WHERE id=?", (did,)
        ).fetchone()
        return self._draft(r) if r else None

    @staticmethod
    def _draft(r: tuple) -> Draft:
        return Draft(r[0], r[1], fields_from_json(json.loads(r[2])), list(json.loads(r[3])), r[4])

    def drafts(self) -> list[Draft]:
        rows = self._db.execute("SELECT id, created, fields, files, origin FROM drafts ORDER BY created DESC")
        return [self._draft(r) for r in rows.fetchall()]

    def drop_draft(self, did: str) -> None:
        self._db.execute("DELETE FROM drafts WHERE id=?", (did,))
        self._db.commit()

    # -- letters --------------------------------------------------------------------------------
    def add_letter(self, f: Fields, path: str, library_id: int | None, now: datetime) -> Letter:
        cur = self._db.execute(
            "INSERT INTO letters (created, path, library_id, sender, type, date, fields)"
            " VALUES (?,?,?,?,?,?,?)",
            (
                now.isoformat(timespec="seconds"),
                path,
                library_id,
                f.sender,
                f.type,
                f.date,
                json.dumps(f.json()),
            ),
        )
        lid = int(cur.lastrowid or 0)
        for d in f.deadlines:
            self._db.execute(
                "INSERT INTO deadlines (letter_id, due, what) VALUES (?,?,?)", (lid, d.date, d.what)
            )
        self._db.commit()
        letter = self.letter(lid)
        assert letter is not None
        return letter

    _LCOLS = "id, created, path, library_id, fields, action_done"

    @staticmethod
    def _letter(r: tuple) -> Letter:
        return Letter(r[0], r[1], r[2], r[3], fields_from_json(json.loads(r[4])), bool(r[5]))

    def letter(self, lid: int) -> Letter | None:
        r = self._db.execute(f"SELECT {self._LCOLS} FROM letters WHERE id=?", (lid,)).fetchone()
        return self._letter(r) if r else None

    def letters(self) -> list[Letter]:
        rows = self._db.execute(f"SELECT {self._LCOLS} FROM letters ORDER BY date DESC, id DESC")
        return [self._letter(r) for r in rows.fetchall()]

    def drop_letter(self, lid: int) -> None:
        self._db.execute("DELETE FROM deadlines WHERE letter_id=?", (lid,))
        self._db.execute("DELETE FROM letters WHERE id=?", (lid,))
        self._db.commit()

    def set_action_done(self, lid: int, done: bool = True) -> bool:
        cur = self._db.execute("UPDATE letters SET action_done=? WHERE id=?", (int(done), lid))
        self._db.execute("UPDATE deadlines SET done=? WHERE letter_id=?", (int(done), lid))
        self._db.commit()
        return cur.rowcount > 0

    # -- deadlines ------------------------------------------------------------------------------
    def deadlines(self, start: str, end: str, open_only: bool = True) -> list[tuple[int, int, Deadline]]:
        """(deadline id, letter id, deadline) with start <= due <= end (ISO dates), soonest first."""
        sql = "SELECT id, letter_id, due, what FROM deadlines WHERE due >= ? AND due <= ?"
        sql += " AND done = 0" if open_only else ""
        rows = self._db.execute(sql + " ORDER BY due, id", (start, end)).fetchall()
        return [(r[0], r[1], Deadline(r[2], r[3])) for r in rows]

    def was_sent(self, key: str) -> bool:
        return self._db.execute("SELECT 1 FROM sent WHERE key=?", (key,)).fetchone() is not None

    def mark_sent(self, key: str, now: datetime) -> None:
        self._db.execute("INSERT OR REPLACE INTO sent (key, at) VALUES (?,?)", (key, now.isoformat()))
        self._db.commit()
