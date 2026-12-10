"""SQLite store of inside jokes with an FTS5 index (``jokes.db``). Shared members open the same file
(WAL, 5 s busy timeout). Times are epoch seconds. ``notices`` carries the "saved a new joke" lines to the
other members' Jarvis (``to_instance``; delivered once)."""

from __future__ import annotations

import re
import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path

from ..util.db import connect

BUSY_TIMEOUT_MS = 5000
MAX_TITLE = 200
MAX_STORY = 2000
COLS = "id, title, story, added_by, date_origin, tags, people, last_used, use_count, created"
_WORD = re.compile(r"\w+", re.UNICODE)


@dataclass(frozen=True)
class Joke:
    id: int
    title: str
    story: str
    added_by: str
    date_origin: str
    tags: str
    people: str
    last_used: float | None
    use_count: int
    created: float

    def tag_list(self) -> list[str]:
        return [t for t in self.tags.split(",") if t]

    def as_dict(self) -> dict:
        return {
            "id": self.id,
            "title": self.title,
            "story": self.story,
            "added_by": self.added_by,
            "date": self.date_origin,
            "tags": self.tag_list(),
            "people": self.people,
            "last_used": self.last_used,
            "use_count": self.use_count,
            "created": self.created,
        }


def words(text: str) -> list[str]:
    return [w.casefold() for w in _WORD.findall(text)]


def norm_tags(tags: str | list[str] | None) -> str:
    items = tags.split(",") if isinstance(tags, str) else (tags or [])
    return ",".join(dict.fromkeys(t.strip().casefold().lstrip("#") for t in items if t.strip()))


class JokeStore:
    def __init__(self, path: Path | str) -> None:
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._db = connect(str(path), timeout=BUSY_TIMEOUT_MS / 1000)
        self._db.execute(f"PRAGMA busy_timeout={BUSY_TIMEOUT_MS}")
        if str(path) != ":memory:":
            self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute(
            "CREATE TABLE IF NOT EXISTS jokes (id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL, "
            "story TEXT NOT NULL DEFAULT '', added_by TEXT NOT NULL DEFAULT '', "
            "date_origin TEXT NOT NULL DEFAULT '', tags TEXT NOT NULL DEFAULT '', "
            "people TEXT NOT NULL DEFAULT '', last_used REAL, use_count INTEGER NOT NULL DEFAULT 0, "
            "created REAL NOT NULL)"
        )
        self._db.execute("CREATE VIRTUAL TABLE IF NOT EXISTS jokes_fts USING fts5(title, story, tags)")
        self._db.execute(
            "CREATE TABLE IF NOT EXISTS notices (id INTEGER PRIMARY KEY AUTOINCREMENT, "
            "to_instance TEXT NOT NULL, text TEXT NOT NULL, created REAL NOT NULL, "
            "delivered INTEGER NOT NULL DEFAULT 0)"
        )
        self._db.execute(
            "CREATE TABLE IF NOT EXISTS uses (id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, "
            "instance TEXT NOT NULL, chat TEXT NOT NULL DEFAULT '', joke_id INTEGER NOT NULL)"
        )
        self._db.execute("CREATE TABLE IF NOT EXISTS pauses (instance TEXT PRIMARY KEY, until REAL NOT NULL)")
        self._db.commit()

    def close(self) -> None:
        self._db.close()

    def _index(self, j_id: int, title: str, story: str, tags: str) -> None:
        self._db.execute("DELETE FROM jokes_fts WHERE rowid=?", (j_id,))
        self._db.execute(
            "INSERT INTO jokes_fts (rowid, title, story, tags) VALUES (?,?,?,?)",
            (j_id, title, story, tags.replace(",", " ")),
        )

    def add(
        self,
        title: str,
        story: str = "",
        added_by: str = "",
        date_origin: str = "",
        tags: str | list[str] | None = None,
        people: str = "",
        now: float | None = None,
    ) -> Joke:
        t = norm_tags(tags)
        with self._db.lock:
            cur = self._db.execute(
                "INSERT INTO jokes (title, story, added_by, date_origin, tags, people, created) "
                "VALUES (?,?,?,?,?,?,?)",
                (title, story, added_by, date_origin, t, people, now or time.time()),
            )
            jid = int(cur.lastrowid or 0)
            self._index(jid, title, story, t)
            self._db.commit()
        return self.get(jid)  # type: ignore[return-value]

    def get(self, jid: int) -> Joke | None:
        r = self._db.execute(f"SELECT {COLS} FROM jokes WHERE id=?", (jid,)).fetchone()
        return Joke(*r) if r else None

    def update(self, jid: int, **fields: str | list[str]) -> Joke | None:
        cur = self.get(jid)
        if cur is None:
            return None
        title = str(fields.get("title", cur.title))
        story = str(fields.get("story", cur.story))
        tags = norm_tags(fields["tags"]) if "tags" in fields else cur.tags  # type: ignore[arg-type]
        with self._db.lock:
            self._db.execute(
                "UPDATE jokes SET title=?, story=?, tags=?, people=?, date_origin=? WHERE id=?",
                (
                    title,
                    story,
                    tags,
                    str(fields.get("people", cur.people)),
                    str(fields.get("date_origin", cur.date_origin)),
                    jid,
                ),
            )
            self._index(jid, title, story, tags)
            self._db.commit()
        return self.get(jid)

    def delete(self, jid: int) -> bool:
        with self._db.lock:
            n = self._db.execute("DELETE FROM jokes WHERE id=?", (jid,)).rowcount
            self._db.execute("DELETE FROM jokes_fts WHERE rowid=?", (jid,))
            self._db.commit()
        return n > 0

    def recent(self, limit: int = 10) -> list[Joke]:
        rows = self._db.execute(f"SELECT {COLS} FROM jokes ORDER BY created DESC, id DESC LIMIT ?", (limit,))
        return [Joke(*r) for r in rows.fetchall()]

    def all(self) -> list[Joke]:
        return [Joke(*r) for r in self._db.execute(f"SELECT {COLS} FROM jokes").fetchall()]

    def count(self) -> int:
        return int(self._db.execute("SELECT COUNT(*) FROM jokes").fetchone()[0])

    def find(self, query: str, limit: int = 5) -> list[Joke]:
        """Jokes matching any word of ``query`` (FTS5 over title, story and tags), best match first."""
        ws = list(dict.fromkeys(words(query)))
        if not ws:
            return []
        match = " OR ".join('"' + w.replace('"', "") + '"*' if len(w) > 3 else f'"{w}"' for w in ws)
        try:
            rows = self._db.execute(
                "SELECT j.id, j.title, j.story, j.added_by, j.date_origin, j.tags, j.people, j.last_used, "
                "j.use_count, j.created FROM jokes_fts f JOIN jokes j ON j.id=f.rowid "
                "WHERE jokes_fts MATCH ? ORDER BY bm25(jokes_fts, 5.0, 1.0, 3.0) LIMIT ?",
                (match, limit),
            ).fetchall()
        except sqlite3.OperationalError:
            return []
        return [Joke(*r) for r in rows]

    def by_tag(self, tag: str) -> list[Joke]:
        t = norm_tags(tag)
        if not t:
            return []
        rows = self._db.execute(
            f"SELECT {COLS} FROM jokes WHERE ','||tags||',' LIKE ? ORDER BY created DESC", (f"%,{t},%",)
        )
        return [Joke(*r) for r in rows.fetchall()]

    def mark_used(self, jid: int, now: float | None = None) -> None:
        with self._db.lock:
            self._db.execute(
                "UPDATE jokes SET last_used=?, use_count=use_count+1 WHERE id=?", (now or time.time(), jid)
            )
            self._db.commit()

    # -- notices to the other members -------------------------------------------------------
    def add_notice(self, to_instance: str, text: str, now: float | None = None) -> None:
        with self._db.lock:
            self._db.execute(
                "INSERT INTO notices (to_instance, text, created) VALUES (?,?,?)",
                (to_instance, text, now or time.time()),
            )
            self._db.commit()

    def pending_notices(self, to_instance: str) -> list[tuple[int, str]]:
        rows = self._db.execute(
            "SELECT id, text FROM notices WHERE to_instance=? AND delivered=0 ORDER BY id", (to_instance,)
        )
        return [(int(r[0]), str(r[1])) for r in rows.fetchall()]

    def mark_delivered(self, notice_id: int) -> None:
        with self._db.lock:
            self._db.execute("UPDATE notices SET delivered=1 WHERE id=?", (notice_id,))
            self._db.commit()

    # -- usage log (budget) and pause, per instance ----------------------------------------------
    def log_use(self, instance: str, chat: str, jid: int, now: float | None = None) -> None:
        with self._db.lock:
            self._db.execute(
                "INSERT INTO uses (ts, instance, chat, joke_id) VALUES (?,?,?,?)",
                (now or time.time(), instance, chat, jid),
            )
            self._db.commit()

    def uses_since(self, instance: str, since: float) -> int:
        r = self._db.execute("SELECT COUNT(*) FROM uses WHERE instance=? AND ts>=?", (instance, since))
        return int(r.fetchone()[0])

    def set_pause(self, instance: str, until: float | None) -> None:
        with self._db.lock:
            if until is None:
                self._db.execute("DELETE FROM pauses WHERE instance=?", (instance,))
            else:
                self._db.execute(
                    "INSERT OR REPLACE INTO pauses (instance, until) VALUES (?,?)", (instance, until)
                )
            self._db.commit()

    def paused_until(self, instance: str) -> float:
        r = self._db.execute("SELECT until FROM pauses WHERE instance=?", (instance,)).fetchone()
        return float(r[0]) if r else 0.0
