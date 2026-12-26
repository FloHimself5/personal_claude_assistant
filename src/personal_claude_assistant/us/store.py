# ruff: noqa: E501
"""SQLite stores of the `us` feature.

``UsStore`` is the shared db (``<root>/shared/us/us.db``). It is the hard wall (C60): every row has an ``owner``
(instance) and ``visible_to`` (``both`` or ``,name,name,``); every read goes through ``_vis()`` so the calling
instance only ever gets its own rows, rows visible to it and rows visible to both. The one privileged write is
``reveal_answers`` (flips both answers of a question to ``both`` once everyone answered) and it logs what crossed.

``PrivateStore`` lives in the instance's own ``data/`` and is never shared: surprises stay here until reveal."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any

from ..util.db import connect

BUSY_TIMEOUT_MS = 5000
BOTH = "both"


def vis_of(*names: str) -> str:
    """``visible_to`` value for the given instances (``both`` is passed through as is)."""
    return BOTH if BOTH in names else "," + ",".join(names) + ","


def _open(path: Path | str):
    if str(path) != ":memory:":
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    db = connect(str(path), timeout=BUSY_TIMEOUT_MS / 1000)
    db.execute(f"PRAGMA busy_timeout={BUSY_TIMEOUT_MS}")
    if str(path) != ":memory:":
        db.execute("PRAGMA journal_mode=WAL")
    return db


_SCHEMA = (
    "CREATE TABLE IF NOT EXISTS dates (id INTEGER PRIMARY KEY AUTOINCREMENT, owner TEXT NOT NULL, "
    "visible_to TEXT NOT NULL, title TEXT NOT NULL, kind TEXT NOT NULL, year INTEGER, month INTEGER NOT NULL, "
    "day INTEGER NOT NULL, yearly INTEGER NOT NULL, leads TEXT NOT NULL, created TEXT NOT NULL)",
    "CREATE TABLE IF NOT EXISTS qasked (qdate TEXT PRIMARY KEY, qid TEXT NOT NULL, owner TEXT NOT NULL, "
    "visible_to TEXT NOT NULL)",
    "CREATE TABLE IF NOT EXISTS qstate (owner TEXT NOT NULL, visible_to TEXT NOT NULL, qdate TEXT NOT NULL, "
    "state TEXT NOT NULL, asked_at TEXT NOT NULL, reasked INTEGER NOT NULL DEFAULT 0, PRIMARY KEY (owner, qdate))",
    "CREATE TABLE IF NOT EXISTS answers (owner TEXT NOT NULL, visible_to TEXT NOT NULL, qdate TEXT NOT NULL, "
    "qid TEXT NOT NULL, text TEXT NOT NULL, created TEXT NOT NULL, PRIMARY KEY (owner, qdate))",
    "CREATE TABLE IF NOT EXISTS notes (id INTEGER PRIMARY KEY AUTOINCREMENT, owner TEXT NOT NULL, "
    "visible_to TEXT NOT NULL, to_instance TEXT NOT NULL, kind TEXT NOT NULL DEFAULT 'thanks', "
    "text TEXT NOT NULL, created TEXT NOT NULL, delivered_at TEXT)",
    "CREATE TABLE IF NOT EXISTS settings (owner TEXT NOT NULL, visible_to TEXT NOT NULL, key TEXT NOT NULL, "
    "value TEXT NOT NULL, PRIMARY KEY (owner, key))",
    "CREATE TABLE IF NOT EXISTS seen (owner TEXT NOT NULL, visible_to TEXT NOT NULL, kind TEXT NOT NULL, "
    "ref TEXT NOT NULL, PRIMARY KEY (owner, kind, ref))",
    "CREATE TABLE IF NOT EXISTS crossed (id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT NOT NULL, "
    "owner TEXT NOT NULL, visible_to TEXT NOT NULL, to_instance TEXT NOT NULL, kind TEXT NOT NULL, "
    "summary TEXT NOT NULL)",
    "CREATE TABLE IF NOT EXISTS bucket (id INTEGER PRIMARY KEY AUTOINCREMENT, owner TEXT NOT NULL, "
    "visible_to TEXT NOT NULL, title TEXT NOT NULL, kind TEXT NOT NULL, link TEXT NOT NULL DEFAULT '', "
    "created TEXT NOT NULL, done_at TEXT, done_note TEXT NOT NULL DEFAULT '', done_link TEXT NOT NULL DEFAULT '')",
    "CREATE TABLE IF NOT EXISTS swipes (owner TEXT NOT NULL, visible_to TEXT NOT NULL, item_id INTEGER NOT NULL, "
    "vote TEXT NOT NULL, created TEXT NOT NULL, PRIMARY KEY (owner, item_id))",
    "CREATE TABLE IF NOT EXISTS matches (item_id INTEGER PRIMARY KEY, owner TEXT NOT NULL, "
    "visible_to TEXT NOT NULL, created TEXT NOT NULL)",
    "CREATE TABLE IF NOT EXISTS sinterests (owner TEXT NOT NULL, visible_to TEXT NOT NULL, key TEXT NOT NULL, "
    "name TEXT NOT NULL, kind TEXT NOT NULL, created TEXT NOT NULL, PRIMARY KEY (owner, key))",
    "CREATE TABLE IF NOT EXISTS sdeclines (owner TEXT NOT NULL, visible_to TEXT NOT NULL, key TEXT NOT NULL, "
    "created TEXT NOT NULL, PRIMARY KEY (owner, key))",
    "CREATE TABLE IF NOT EXISTS presence (owner TEXT PRIMARY KEY, visible_to TEXT NOT NULL, state TEXT NOT NULL, "
    "eta_min INTEGER, updated_at TEXT NOT NULL, paused_until TEXT)",
)
TABLES = (
    "dates",
    "qasked",
    "qstate",
    "answers",
    "notes",
    "settings",
    "seen",
    "crossed",
    "bucket",
    "swipes",
    "matches",
    "presence",
    "sinterests",
    "sdeclines",
)
PRESENCE_STATES = ("home", "away", "on_the_way", "paused")
"""The only values the presence row can hold (C63): no coordinates, places or zones ever cross."""


def _iso(dt: datetime) -> str:
    return dt.isoformat(timespec="seconds")


class UsStore:
    def __init__(self, path: Path | str, me: str) -> None:
        self.me, self.path = me, Path(path)
        self._db = _open(path)
        for stmt in _SCHEMA:
            self._db.execute(stmt)
        self._db.commit()

    def close(self) -> None:
        self._db.close()

    # -- the wall ------------------------------------------------------------------------------
    def _vis(self) -> tuple[str, list[Any]]:
        # instr, not LIKE: "_" is allowed in instance names and is a wildcard in LIKE (and LIKE ignores case)
        return "(owner = ? OR visible_to = 'both' OR instr(visible_to, ?) > 0)", [self.me, f",{self.me},"]

    def _select(self, table: str, where: str = "1", args: tuple = (), tail: str = "") -> list[Any]:
        if table not in TABLES:
            raise ValueError(table)
        clause, vargs = self._vis()
        sql = f"SELECT * FROM {table} WHERE {clause} AND ({where}) {tail}"
        cur = self._db.execute(sql, [*vargs, *args])
        cols = [c[0] for c in cur.description]
        return [dict(zip(cols, r, strict=True)) for r in cur.fetchall()]

    # -- dates ---------------------------------------------------------------------------------
    def add_date(self, row: dict[str, Any], shared: bool, now: datetime, to_partner: str = "") -> int:
        vis = BOTH if shared else vis_of(self.me)
        cur = self._db.execute(
            "INSERT INTO dates (owner, visible_to, title, kind, year, month, day, yearly, leads, created) "
            "VALUES (?,?,?,?,?,?,?,?,?,?)",
            (self.me, vis, row["title"], row["kind"], row.get("year"), row["month"], row["day"],
             int(row["yearly"]), json.dumps(row["leads"]), _iso(now)),
        )  # fmt: skip
        self._db.commit()
        if shared:
            self.log_cross(now, "date", f"shared date: {row['title']}", to=to_partner)
        return int(cur.lastrowid)

    def dates(self) -> list[dict[str, Any]]:
        rows = self._select("dates", tail="ORDER BY id")
        for r in rows:
            r["leads"] = json.loads(r["leads"])
        return rows

    def remove_date(self, date_id: int) -> bool:
        cur = self._db.execute("DELETE FROM dates WHERE id=? AND owner=?", (date_id, self.me))
        self._db.commit()
        return cur.rowcount > 0

    def reminded(self, date_id: int, on_day: str, lead: int) -> bool:
        key = f"{date_id}:{on_day}:{lead}"
        return bool(self._select("seen", "kind='remind' AND ref=? AND owner=?", (key, self.me)))

    def mark_reminded(self, date_id: int, on_day: str, lead: int) -> None:
        self.mark_seen("remind", f"{date_id}:{on_day}:{lead}")

    # -- settings ------------------------------------------------------------------------------
    def set_setting(self, key: str, value: str, shared: bool = False) -> None:
        vis = BOTH if shared else vis_of(self.me)
        self._db.execute(
            "INSERT INTO settings (owner, visible_to, key, value) VALUES (?,?,?,?) "
            "ON CONFLICT(owner, key) DO UPDATE SET value=excluded.value, visible_to=excluded.visible_to",
            (self.me, vis, key, value),
        )
        self._db.commit()

    def setting(self, owner: str, key: str, default: str = "") -> str:
        rows = self._select("settings", "owner=? AND key=?", (owner, key))
        return rows[0]["value"] if rows else default

    # -- seen markers --------------------------------------------------------------------------
    def mark_seen(self, kind: str, ref: str) -> None:
        self._db.execute(
            "INSERT OR IGNORE INTO seen (owner, visible_to, kind, ref) VALUES (?,?,?,?)",
            (self.me, vis_of(self.me), kind, ref),
        )
        self._db.commit()

    def is_seen(self, kind: str, ref: str) -> bool:
        return bool(self._select("seen", "kind=? AND ref=? AND owner=?", (kind, ref, self.me)))

    # -- questions -----------------------------------------------------------------------------
    def question_for(self, qdate: str) -> str | None:
        rows = self._select("qasked", "qdate=?", (qdate,))
        return rows[0]["qid"] if rows else None

    def put_question(self, qdate: str, qid: str) -> str:
        """First writer wins (both Jarvis agree on the day's question); returns the stored id."""
        self._db.execute(
            "INSERT OR IGNORE INTO qasked (qdate, qid, owner, visible_to) VALUES (?,?,?,?)",
            (qdate, qid, self.me, BOTH),
        )
        self._db.commit()
        return self.question_for(qdate) or qid

    def asked_ids(self, since: str) -> set[str]:
        return {r["qid"] for r in self._select("qasked", "qdate>=?", (since,))}

    def qstate(self, qdate: str) -> dict[str, Any] | None:
        rows = self._select("qstate", "qdate=? AND owner=?", (qdate, self.me))
        return rows[0] if rows else None

    def set_qstate(self, qdate: str, state: str, now: datetime, reasked: int | None = None) -> None:
        cur = self.qstate(qdate)
        asked_at = cur["asked_at"] if cur else _iso(now)
        re = reasked if reasked is not None else (cur["reasked"] if cur else 0)
        self._db.execute(
            "INSERT OR REPLACE INTO qstate (owner, visible_to, qdate, state, asked_at, reasked) "
            "VALUES (?,?,?,?,?,?)",
            (self.me, vis_of(self.me), qdate, state, asked_at, re),
        )
        self._db.commit()

    def open_question_date(self) -> str | None:
        rows = self._select("qstate", "owner=? AND state='asked'", (self.me,), "ORDER BY qdate DESC")
        return rows[0]["qdate"] if rows else None

    def put_answer(self, qdate: str, qid: str, text: str, now: datetime) -> None:
        self._db.execute(
            "INSERT OR REPLACE INTO answers (owner, visible_to, qdate, qid, text, created) VALUES (?,?,?,?,?,?)",
            (self.me, vis_of(self.me), qdate, qid, text, _iso(now)),
        )
        self._db.commit()

    def reveal_answers(self, qdate: str, names: list[str], now: datetime) -> bool:
        """Privileged: when every member answered `qdate`, make the answers visible to both (and log it)."""
        with self._db.lock:
            cur = self._db.execute("SELECT owner FROM answers WHERE qdate=?", (qdate,))
            have = {r[0] for r in cur.fetchall()}
            if not set(names) <= have or len(names) < 2:
                return False
            self._db.execute("UPDATE answers SET visible_to='both' WHERE qdate=?", (qdate,))
            for n in names:
                self._db.execute(
                    "INSERT INTO crossed (at, owner, visible_to, to_instance, kind, summary) VALUES (?,?,?,?,?,?)",
                    (_iso(now), n, vis_of(*names), next((x for x in names if x != n), n), "answer",
                     f"answer to the question of {qdate} (after both answered)"),
                )  # fmt: skip
            self._db.commit()
        return True

    def revealed_unseen(self) -> list[dict[str, Any]]:
        """Question dates whose answers I can see (``both``) and have not been shown yet."""
        out: dict[str, dict[str, Any]] = {}
        for r in self._select("answers", "visible_to='both'", tail="ORDER BY qdate"):
            if self.is_seen("reveal", r["qdate"]):
                continue
            d = out.setdefault(r["qdate"], {"qdate": r["qdate"], "qid": r["qid"], "answers": {}})
            d["answers"][r["owner"]] = r["text"]
        return list(out.values())

    # -- notes ---------------------------------------------------------------------------------
    def add_note(self, to: str, text: str, now: datetime, kind: str = "thanks") -> int:
        cur = self._db.execute(
            "INSERT INTO notes (owner, visible_to, to_instance, kind, text, created) VALUES (?,?,?,?,?,?)",
            (self.me, vis_of(self.me, to), to, kind, text, _iso(now)),
        )
        self._db.commit()
        return int(cur.lastrowid)

    def inbox(self) -> list[dict[str, Any]]:
        return self._select("notes", "to_instance=? AND delivered_at IS NULL", (self.me,), "ORDER BY id")

    def mark_note_delivered(self, note_id: int, now: datetime) -> None:
        self._db.execute(
            "UPDATE notes SET delivered_at=? WHERE id=? AND to_instance=? AND delivered_at IS NULL",
            (_iso(now), note_id, self.me),
        )
        self._db.commit()

    # -- presence (C63): one row per person, overwritten, no history --------------------------
    def put_presence(
        self, state: str, eta_min: int | None, now: datetime, paused_until: str | None = None
    ) -> None:
        if state not in PRESENCE_STATES:
            raise ValueError(f"bad presence state {state!r}")
        if eta_min is not None and (state != "on_the_way" or not isinstance(eta_min, int) or eta_min < 0):
            raise ValueError("eta only for on_the_way, whole minutes")
        if paused_until is not None:
            datetime.fromisoformat(paused_until)  # a timestamp, nothing else
        self._db.execute(
            "INSERT OR REPLACE INTO presence (owner, visible_to, state, eta_min, updated_at, paused_until) "
            "VALUES (?,?,?,?,?,?)",
            (self.me, BOTH, state, eta_min, _iso(now), paused_until),
        )
        self._db.commit()

    def presence(self, owner: str) -> dict[str, Any] | None:
        rows = self._select("presence", "owner=?", (owner,))
        return rows[0] if rows else None

    def clear_presence(self) -> bool:
        cur = self._db.execute("DELETE FROM presence WHERE owner=?", (self.me,))
        self._db.commit()
        return cur.rowcount > 0

    # -- what crossed --------------------------------------------------------------------------
    def log_cross(self, now: datetime, kind: str, summary: str, to: str = "", owner: str = "") -> None:
        owner = owner or self.me
        to = to or self.me
        self._db.execute(
            "INSERT INTO crossed (at, owner, visible_to, to_instance, kind, summary) VALUES (?,?,?,?,?,?)",
            (_iso(now), owner, vis_of(owner, to) if to != owner else vis_of(owner), to, kind, summary),
        )
        self._db.commit()

    def crossings(self, limit: int = 20) -> list[dict[str, Any]]:
        rows = self._select("crossed", "1", tail="ORDER BY id DESC")
        return rows[:limit]


class PrivateStore:
    """Instance-local store (never in the share point): surprises until their reveal, own switches."""

    def __init__(self, path: Path | str) -> None:
        self._db = _open(path)
        self._db.execute(
            "CREATE TABLE IF NOT EXISTS surprises (id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL, "
            "reveal_at TEXT NOT NULL, notes TEXT NOT NULL DEFAULT '', events TEXT NOT NULL DEFAULT '[]', "
            "slots TEXT NOT NULL DEFAULT '[]', snooze_until TEXT, revealed_at TEXT)"
        )
        self._db.execute("CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        self._db.commit()

    def close(self) -> None:
        self._db.close()

    def setting(self, key: str) -> str | None:
        row = self._db.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return row[0] if row else None

    def set_setting(self, key: str, value: str) -> None:
        self._db.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?,?)", (key, value))
        self._db.commit()

    def add(self, title: str, reveal_at: str, notes: str, events: list[dict], slots: list[list[str]]) -> int:
        cur = self._db.execute(
            "INSERT INTO surprises (title, reveal_at, notes, events, slots) VALUES (?,?,?,?,?)",
            (title, reveal_at, notes, json.dumps(events), json.dumps(slots)),
        )
        self._db.commit()
        return int(cur.lastrowid)

    def _rows(self, where: str = "1", args: tuple = ()) -> list[dict[str, Any]]:
        cur = self._db.execute(f"SELECT * FROM surprises WHERE {where} ORDER BY reveal_at", args)
        cols = [c[0] for c in cur.description]
        rows = [dict(zip(cols, r, strict=True)) for r in cur.fetchall()]
        for r in rows:
            r["events"], r["slots"] = json.loads(r["events"]), json.loads(r["slots"])
        return rows

    def open(self) -> list[dict[str, Any]]:
        return self._rows("revealed_at IS NULL")

    def get(self, sid: int) -> dict[str, Any] | None:
        rows = self._rows("id=?", (sid,))
        return rows[0] if rows else None

    def snooze(self, sid: int, until: str) -> None:
        self._db.execute("UPDATE surprises SET snooze_until=? WHERE id=?", (until, sid))
        self._db.commit()

    def mark_revealed(self, sid: int, at: str) -> None:
        self._db.execute("UPDATE surprises SET revealed_at=? WHERE id=?", (at, sid))
        self._db.commit()

    def delete(self, sid: int) -> bool:
        cur = self._db.execute("DELETE FROM surprises WHERE id=?", (sid,))
        self._db.commit()
        return cur.rowcount > 0
