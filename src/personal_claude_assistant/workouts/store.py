"""SQLite store of one instance's workouts (``<data_dir>/workouts.db``; never shared between instances).

Tables: ``exercises`` (starter library + custom ones), ``workouts`` (a session: start, finish, template),
``sets`` (kg, reps, seconds, metres, RPE, warm-up flag, done_at), ``templates`` (a saved session plan) and
``prefs`` (unit, partner summary). Weights are always kg; times are naive local ISO strings."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from ..util.db import connect
from .library import STARTER, keys_for

BUSY_MS = 5000
_EX = "SELECT id, key, name_en, name_de, kind, aliases, custom, muscle, equipment FROM exercises"

SCHEMA = """
CREATE TABLE IF NOT EXISTS exercises (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    key TEXT NOT NULL UNIQUE,
    name_en TEXT NOT NULL,
    name_de TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'weight',
    aliases TEXT NOT NULL DEFAULT '[]',
    custom INTEGER NOT NULL DEFAULT 0,
    muscle TEXT NOT NULL DEFAULT '',
    equipment TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS workouts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    title TEXT NOT NULL DEFAULT '',
    template_id INTEGER,
    source TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS sets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    workout_id INTEGER NOT NULL REFERENCES workouts(id) ON DELETE CASCADE,
    exercise_id INTEGER NOT NULL REFERENCES exercises(id),
    pos INTEGER NOT NULL DEFAULT 0,
    weight_kg REAL,
    reps INTEGER,
    seconds INTEGER,
    metres REAL,
    rpe REAL,
    warmup INTEGER NOT NULL DEFAULT 0,
    done_at TEXT NOT NULL,
    client_id TEXT UNIQUE
);
CREATE INDEX IF NOT EXISTS sets_ex ON sets(exercise_id, done_at);
CREATE INDEX IF NOT EXISTS sets_wo ON sets(workout_id, pos);
CREATE TABLE IF NOT EXISTS templates (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    items TEXT NOT NULL DEFAULT '[]',
    created TEXT NOT NULL,
    uses INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS prefs (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""


@dataclass
class Exercise:
    id: int
    key: str
    name_en: str
    name_de: str
    kind: str
    aliases: list[str] = field(default_factory=list)
    custom: bool = False
    muscle: str = ""
    equipment: str = ""

    def name(self, lang: str = "en") -> str:
        return self.name_de if lang == "de" else self.name_en

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class SetRow:
    id: int
    workout_id: int
    exercise_id: int
    pos: int
    weight_kg: float | None
    reps: int | None
    seconds: int | None
    metres: float | None
    rpe: float | None
    warmup: bool
    done_at: str
    speed_kmh: float | None = None
    incline_pct: float | None = None
    level: float | None = None
    """Cardio extras: treadmill/bike speed (km/h), treadmill incline (%), machine resistance level."""

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Workout:
    id: int
    started_at: str
    finished_at: str | None
    title: str
    template_id: int | None
    source: str

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Template:
    id: int
    name: str
    items: list[dict[str, Any]]
    """[{exercise_id, sets: [{weight_kg, reps, seconds, metres}]}] in order."""
    created: str
    uses: int

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


_SET_COLS = (
    "id, workout_id, exercise_id, pos, weight_kg, reps, seconds, metres, rpe, warmup, done_at, "
    "speed_kmh, incline_pct, level"
)
_CARDIO_COLS = ("speed_kmh", "incline_pct", "level")


def _set(r: Any) -> SetRow:
    return SetRow(
        r[0], r[1], r[2], r[3], r[4], r[5], r[6], r[7], r[8], bool(r[9]), r[10], r[11], r[12], r[13]
    )


def _workout(r: Any) -> Workout:
    return Workout(r[0], r[1], r[2], r[3], r[4], r[5])


def _exercise(r: Any) -> Exercise:
    return Exercise(
        r[0], r[1], r[2], r[3], r[4], json.loads(r[5] or "[]"), bool(r[6]), r[7] or "", r[8] or ""
    )


class WorkoutStore:
    def __init__(self, path: Path | str) -> None:
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        self._db = connect(str(path), timeout=BUSY_MS / 1000)
        self._db.execute(f"PRAGMA busy_timeout={BUSY_MS}")
        self._db.execute("PRAGMA foreign_keys=ON")
        if str(path) != ":memory:":
            self._db.execute("PRAGMA journal_mode=WAL")
        self._db.executescript(SCHEMA)
        self._migrate()
        self._seed()
        self._db.commit()

    def close(self) -> None:
        self._db.close()

    def _migrate(self) -> None:
        """Columns added after the first release: ``workouts.client_id`` (the phone's offline id)."""
        ecols = {r[1] for r in self._db.execute("PRAGMA table_info(exercises)")}
        for col in ("muscle", "equipment"):
            if col not in ecols:
                self._db.execute(f"ALTER TABLE exercises ADD COLUMN {col} TEXT NOT NULL DEFAULT ''")
        cols = {r[1] for r in self._db.execute("PRAGMA table_info(workouts)")}
        if "client_id" not in cols:
            self._db.execute("ALTER TABLE workouts ADD COLUMN client_id TEXT")
        scols = {r[1] for r in self._db.execute("PRAGMA table_info(sets)")}
        for col in _CARDIO_COLS:
            if col not in scols:
                self._db.execute(f"ALTER TABLE sets ADD COLUMN {col} REAL")
        self._db.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS workouts_client ON workouts(client_id) "
            "WHERE client_id IS NOT NULL"
        )

    def _seed(self) -> None:
        """Insert starter exercises that are missing (new library entries arrive with updates)."""
        have = {r[0] for r in self._db.execute("SELECT key FROM exercises")}
        rows = [
            (key, en, de, kind, json.dumps(list(aliases), ensure_ascii=False))
            for key, en, de, kind, aliases in STARTER
            if key not in have
        ]
        if rows:
            self._db.executemany(
                "INSERT INTO exercises (key, name_en, name_de, kind, aliases) VALUES (?, ?, ?, ?, ?)", rows
            )

    # -- exercises ---------------------------------------------------------------------------------

    def exercises(self) -> list[Exercise]:
        rows = self._db.execute(_EX + " ORDER BY id")
        return [_exercise(r) for r in rows]

    def exercise(self, eid: int) -> Exercise | None:
        r = self._db.execute(
            _EX + " WHERE id = ?",
            (eid,),
        ).fetchone()
        return _exercise(r) if r else None

    def alias_map(self) -> dict[str, int]:
        """normalized name/alias -> exercise id (custom exercises win a clash)."""
        out: dict[str, int] = {}
        for e in sorted(self.exercises(), key=lambda e: e.custom):
            for k in keys_for(e.name_en, e.name_de, e.aliases):
                out[k] = e.id
        return out

    def add_exercise(
        self,
        key: str,
        name_en: str,
        name_de: str,
        kind: str,
        aliases: list[str],
        muscle: str = "",
        equipment: str = "",
    ) -> Exercise:
        with self._db:
            cur = self._db.execute(
                "INSERT INTO exercises (key, name_en, name_de, kind, aliases, custom, muscle, equipment) "
                "VALUES (?, ?, ?, ?, ?, 1, ?, ?)",
                (key, name_en, name_de, kind, json.dumps(aliases, ensure_ascii=False), muscle, equipment),
            )
        e = self.exercise(int(cur.lastrowid or 0))
        assert e is not None
        return e

    # -- workouts ----------------------------------------------------------------------------------
    _W = "SELECT id, started_at, finished_at, title, template_id, source FROM workouts"

    def workout(self, wid: int) -> Workout | None:
        r = self._db.execute(f"{self._W} WHERE id = ?", (wid,)).fetchone()
        return _workout(r) if r else None

    def open_workouts(self) -> list[Workout]:
        return [_workout(r) for r in self._db.execute(f"{self._W} WHERE finished_at IS NULL ORDER BY id")]

    def workouts(self, limit: int = 50, before: str | None = None, since: str | None = None) -> list[Workout]:
        sql, args = f"{self._W} WHERE 1=1", []
        if before:
            sql, args = sql + " AND started_at < ?", [*args, before]
        if since:
            sql, args = sql + " AND started_at >= ?", [*args, since]
        rows = self._db.execute(sql + " ORDER BY started_at DESC, id DESC LIMIT ?", (*args, limit))
        return [_workout(r) for r in rows]

    def workout_by_client(self, client_id: str) -> Workout | None:
        r = self._db.execute(f"{self._W} WHERE client_id = ?", (client_id,)).fetchone()
        return _workout(r) if r else None

    def start(
        self,
        at: str,
        title: str = "",
        template_id: int | None = None,
        source: str = "",
        client_id: str | None = None,
    ) -> Workout:
        with self._db:
            cur = self._db.execute(
                "INSERT INTO workouts (started_at, title, template_id, source, client_id) "
                "VALUES (?, ?, ?, ?, ?)",
                (at, title, template_id, source, client_id),
            )
        w = self.workout(int(cur.lastrowid or 0))
        assert w is not None
        return w

    def finish(self, wid: int, at: str) -> None:
        with self._db:
            self._db.execute("UPDATE workouts SET finished_at = ? WHERE id = ?", (at, wid))

    def set_title(self, wid: int, title: str) -> None:
        with self._db:
            self._db.execute("UPDATE workouts SET title = ? WHERE id = ?", (title, wid))

    def delete_workout(self, wid: int) -> bool:
        with self._db:
            self._db.execute("DELETE FROM sets WHERE workout_id = ?", (wid,))
            return self._db.execute("DELETE FROM workouts WHERE id = ?", (wid,)).rowcount > 0

    # -- sets --------------------------------------------------------------------------------------
    def add_set(
        self,
        wid: int,
        eid: int,
        at: str,
        *,
        weight_kg: float | None = None,
        reps: int | None = None,
        seconds: int | None = None,
        metres: float | None = None,
        rpe: float | None = None,
        warmup: bool = False,
        client_id: str | None = None,
        speed_kmh: float | None = None,
        incline_pct: float | None = None,
        level: float | None = None,
    ) -> SetRow:
        if client_id and (old := self.set_by_client(client_id)) is not None:
            return old  # a retried upload from the phone's offline queue
        with self._db:
            pos = self._db.execute(
                "SELECT COALESCE(MAX(pos), -1) + 1 FROM sets WHERE workout_id = ?", (wid,)
            ).fetchone()[0]
            cur = self._db.execute(
                "INSERT INTO sets (workout_id, exercise_id, pos, weight_kg, reps, seconds, metres, rpe, "
                "warmup, done_at, client_id, speed_kmh, incline_pct, level) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    wid,
                    eid,
                    pos,
                    weight_kg,
                    reps,
                    seconds,
                    metres,
                    rpe,
                    int(warmup),
                    at,
                    client_id,
                    speed_kmh,
                    incline_pct,
                    level,
                ),  # fmt: skip
            )
        s = self.set(int(cur.lastrowid or 0))
        assert s is not None
        return s

    def upsert_set(self, wid: int, eid: int, at: str, client_id: str, **fields: Any) -> SetRow:
        """The phone's version of set ``client_id`` in workout ``wid``: inserted once, later calls overwrite
        its values (the phone wins for the sets it created)."""
        old = self.set_by_client(client_id)
        if old is None:
            return self.add_set(wid, eid, at, client_id=client_id, **fields)
        allowed = ("weight_kg", "reps", "seconds", "metres", "rpe", "warmup", *_CARDIO_COLS)
        vals = [
            int(bool(fields.get(k)))
            if k == "warmup"
            else fields.get(k, getattr(old, k))
            if k in _CARDIO_COLS
            else fields.get(k)  # old clients omit these
            for k in allowed
        ]
        with self._db:
            self._db.execute(
                "UPDATE sets SET workout_id = ?, exercise_id = ?, weight_kg = ?, reps = ?, seconds = ?, "
                "metres = ?, rpe = ?, warmup = ?, speed_kmh = ?, incline_pct = ?, level = ?, done_at = ? "
                "WHERE id = ?",
                (wid, eid, *vals, at, old.id),
            )
        s = self.set(old.id)
        assert s is not None
        return s

    def delete_by_client(self, wid: int, client_ids: list[str]) -> int:
        """Delete the sets of workout ``wid`` with these client ids (a delete the phone made offline)."""
        if not client_ids:
            return 0
        with self._db:
            marks = ",".join("?" * len(client_ids))
            return self._db.execute(
                f"DELETE FROM sets WHERE workout_id = ? AND client_id IN ({marks})",  # noqa: S608
                (wid, *client_ids),
            ).rowcount

    def client_ids(self, wid: int) -> dict[int, str]:
        """set id -> client id for the sets of ``wid`` that came from the phone."""
        rows = self._db.execute(
            "SELECT id, client_id FROM sets WHERE workout_id = ? AND client_id IS NOT NULL", (wid,)
        )
        return {r[0]: r[1] for r in rows}

    def set(self, sid: int) -> SetRow | None:
        r = self._db.execute(f"SELECT {_SET_COLS} FROM sets WHERE id = ?", (sid,)).fetchone()
        return _set(r) if r else None

    def set_by_client(self, client_id: str) -> SetRow | None:
        r = self._db.execute(f"SELECT {_SET_COLS} FROM sets WHERE client_id = ?", (client_id,)).fetchone()
        return _set(r) if r else None

    def update_set(self, sid: int, **fields: Any) -> SetRow | None:
        allowed = {"weight_kg", "reps", "seconds", "metres", "rpe", "warmup", *_CARDIO_COLS}
        upd = {k: (int(v) if k == "warmup" else v) for k, v in fields.items() if k in allowed}
        if upd:
            with self._db:
                cols = ", ".join(f"{k} = ?" for k in upd)
                self._db.execute(f"UPDATE sets SET {cols} WHERE id = ?", (*upd.values(), sid))  # noqa: S608
        return self.set(sid)

    def delete_sets(self, ids: list[int]) -> int:
        if not ids:
            return 0
        with self._db:
            marks = ",".join("?" * len(ids))
            return self._db.execute(f"DELETE FROM sets WHERE id IN ({marks})", tuple(ids)).rowcount  # noqa: S608

    def sets_of(self, wid: int) -> list[SetRow]:
        rows = self._db.execute(f"SELECT {_SET_COLS} FROM sets WHERE workout_id = ? ORDER BY pos, id", (wid,))
        return [_set(r) for r in rows]

    def sets_for_exercise(self, eid: int, since: str | None = None) -> list[SetRow]:
        sql = f"SELECT {_SET_COLS} FROM sets WHERE exercise_id = ?"
        args: tuple[Any, ...] = (eid,)
        if since:
            sql, args = sql + " AND done_at >= ?", (eid, since)
        return [_set(r) for r in self._db.execute(sql + " ORDER BY done_at, id", args)]

    def all_sets(self, since: str | None = None) -> list[SetRow]:
        sql = f"SELECT {_SET_COLS} FROM sets"
        args: tuple[Any, ...] = ()
        if since:
            sql, args = sql + " WHERE done_at >= ?", (since,)
        return [_set(r) for r in self._db.execute(sql + " ORDER BY done_at, id", args)]

    def last_set_at(self, wid: int) -> str | None:
        return self._db.execute("SELECT MAX(done_at) FROM sets WHERE workout_id = ?", (wid,)).fetchone()[0]

    # -- templates ---------------------------------------------------------------------------------
    _T = "SELECT id, name, items, created, uses FROM templates"

    def templates(self) -> list[Template]:
        rows = self._db.execute(f"{self._T} ORDER BY uses DESC, name")
        return [Template(r[0], r[1], json.loads(r[2]), r[3], r[4]) for r in rows]

    def template(self, tid: int) -> Template | None:
        r = self._db.execute(f"{self._T} WHERE id = ?", (tid,)).fetchone()
        return Template(r[0], r[1], json.loads(r[2]), r[3], r[4]) if r else None

    def add_template(self, name: str, items: list[dict[str, Any]], at: str) -> Template:
        with self._db:
            cur = self._db.execute(
                "INSERT INTO templates (name, items, created) VALUES (?, ?, ?)", (name, json.dumps(items), at)
            )
        t = self.template(int(cur.lastrowid or 0))
        assert t is not None
        return t

    def rename_template(self, tid: int, name: str) -> bool:
        with self._db:
            return self._db.execute("UPDATE templates SET name = ? WHERE id = ?", (name, tid)).rowcount > 0

    def used_template(self, tid: int) -> None:
        with self._db:
            self._db.execute("UPDATE templates SET uses = uses + 1 WHERE id = ?", (tid,))

    def delete_template(self, tid: int) -> bool:
        with self._db:
            return self._db.execute("DELETE FROM templates WHERE id = ?", (tid,)).rowcount > 0

    # -- prefs -------------------------------------------------------------------------------------
    def pref(self, key: str, default: str | None = None) -> str | None:
        r = self._db.execute("SELECT value FROM prefs WHERE key = ?", (key,)).fetchone()
        return r[0] if r else default

    def set_pref(self, key: str, value: str) -> None:
        with self._db:
            self._db.execute(
                "INSERT INTO prefs (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, value),
            )
