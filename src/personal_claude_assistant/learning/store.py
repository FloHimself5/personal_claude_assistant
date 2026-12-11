"""SQLite store for the learning engine (decks, cards, reviews, sessions, streak, levels, settings)."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from ..util.db import LockedConnection, connect
from .fsrs import LEARNING, NEW, MemState
from .immersion import SURFACES, ImmersionState
from .streak import StreakState

SOURCES = ("life", "lesson", "story", "correction", "manual")
SKILLS = ("read", "listen", "speak", "write")
BASE_LANGUAGES = ("en", "de")
CEFR = ("A1", "A2", "B1", "B2", "C1", "C2")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS decks (id INTEGER PRIMARY KEY, language TEXT UNIQUE NOT NULL);
CREATE TABLE IF NOT EXISTS cards (
  id INTEGER PRIMARY KEY, deck_id INTEGER NOT NULL, front TEXT NOT NULL, back TEXT NOT NULL,
  example TEXT NOT NULL DEFAULT '', source TEXT NOT NULL DEFAULT 'manual', tags TEXT NOT NULL DEFAULT '',
  state INTEGER NOT NULL DEFAULT 0, stability REAL NOT NULL DEFAULT 0, difficulty REAL NOT NULL DEFAULT 0,
  due TEXT NOT NULL, last_review TEXT, reps INTEGER NOT NULL DEFAULT 0, lapses INTEGER NOT NULL DEFAULT 0,
  created TEXT NOT NULL, en TEXT NOT NULL DEFAULT '', UNIQUE (deck_id, front));
CREATE INDEX IF NOT EXISTS cards_due ON cards (state, due);
CREATE TABLE IF NOT EXISTS review_log (
  id INTEGER PRIMARY KEY, card_id INTEGER NOT NULL, ts TEXT NOT NULL, day TEXT NOT NULL,
  rating INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS sessions (
  id INTEGER PRIMARY KEY, day TEXT NOT NULL, minutes REAL NOT NULL, xp INTEGER NOT NULL,
  skill TEXT NOT NULL, reviews INTEGER NOT NULL DEFAULT 0, correct INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS streak (id INTEGER PRIMARY KEY CHECK (id = 1), current INTEGER, best INTEGER,
  freezes INTEGER, last_day TEXT);
CREATE TABLE IF NOT EXISTS levels (skill TEXT PRIMARY KEY, cefr TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS known_words (word TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS review_dedupe (client_id TEXT PRIMARY KEY, ts REAL NOT NULL, result TEXT NOT NULL);
"""


def _ts(dt: datetime) -> str:
    return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S")


def _dt(s: str | None) -> datetime | None:
    return datetime.fromisoformat(s).replace(tzinfo=UTC) if s else None


@dataclass
class Card:
    id: int
    deck_id: int
    front: str
    back: str
    example: str
    source: str
    tags: list[str]
    mem: MemState
    created: datetime
    en: str = ""  # English meaning (`back` is German)


@dataclass
class Settings:
    language: str = "fr"
    daily_goal_min: int = 10
    surfaces: list[str] = field(default_factory=list)
    french_days: list[int] = field(default_factory=list)
    full_switch: bool = False
    rescue_switch: bool = False
    rescue_active_until: datetime | None = None
    french_days_random_per_week: int = 0
    paused_until: datetime | None = None
    enabled_on: str | None = None  # ISO date learning was first enabled
    base_language: str = "de"  # which translation the app shows first: "en" or "de"

    def immersion(self, recent_session: bool = True) -> ImmersionState:
        return ImmersionState(
            frozenset(self.surfaces),
            frozenset(self.french_days),
            self.full_switch,
            self.rescue_switch,
            self.rescue_active_until,
            self.french_days_random_per_week,
            self.paused_until,
            date.fromisoformat(self.enabled_on) if self.enabled_on else None,
            recent_session,
            self.language,
        )


class LearningStore:
    def __init__(self, path: str | Path = ":memory:") -> None:
        self.db: LockedConnection = connect(path)
        self.db.executescript(_SCHEMA)
        self._migrate()

    def _migrate(self) -> None:
        """Older databases: add the English column (cards keep `back` as German)."""
        cols = {r[1] for r in self.db.execute("PRAGMA table_info(cards)")}
        if "en" not in cols:
            with self.db:
                self.db.execute("ALTER TABLE cards ADD COLUMN en TEXT NOT NULL DEFAULT ''")

    def seen_review(self, client_id: str) -> dict | None:
        """The answer given for an app review with this `client_id` (a queued offline retry), or None."""
        row = self.db.execute("SELECT result FROM review_dedupe WHERE client_id=?", (client_id,)).fetchone()
        return json.loads(row[0]) if row else None

    def remember_review(self, client_id: str, result: dict, keep_days: int = 30) -> None:
        now = datetime.now(UTC).timestamp()
        with self.db:
            self.db.execute("DELETE FROM review_dedupe WHERE ts < ?", (now - keep_days * 86400,))
            self.db.execute(
                "INSERT OR REPLACE INTO review_dedupe(client_id, ts, result) VALUES (?,?,?)",
                (client_id, now, json.dumps(result)),
            )

    def close(self) -> None:
        self.db.close()

    # -- settings ------------------------------------------------------------------------
    def get_settings(self) -> Settings:
        raw = {k: json.loads(v) for k, v in self.db.execute("SELECT key, value FROM settings")}
        s = Settings()
        for key, val in raw.items():
            if key in ("rescue_active_until", "paused_until"):
                setattr(s, key, datetime.fromisoformat(val) if val else None)
            elif hasattr(s, key):
                setattr(s, key, val)
        return s

    def update_settings(self, **changes: object) -> Settings:
        s = self.get_settings()
        for key, val in changes.items():
            if not hasattr(s, key):
                raise KeyError(key)
            if key == "surfaces":
                bad = set(val) - set(SURFACES)  # type: ignore[arg-type]
                if bad:
                    raise ValueError(f"unknown surfaces: {sorted(bad)}")
            if key == "french_days" and any(not 0 <= d <= 6 for d in val):  # type: ignore[attr-defined]
                raise ValueError("french_days must be 0-6")
            if key == "french_days_random_per_week" and not 0 <= int(val) <= 7:  # type: ignore[call-overload]
                raise ValueError("french_days_random_per_week must be 0-7")
            if key == "base_language" and val not in BASE_LANGUAGES:
                raise ValueError("base_language must be en or de")
            store_val = val.isoformat() if isinstance(val, datetime) else val
            with self.db:
                self.db.execute(
                    "INSERT INTO settings VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                    (key, json.dumps(store_val)),
                )
        return self.get_settings()

    # -- decks & cards -------------------------------------------------------------------
    def deck_id(self, language: str | None = None) -> int:
        language = language or self.get_settings().language
        with self.db:
            self.db.execute("INSERT OR IGNORE INTO decks (language) VALUES (?)", (language,))
        return self.db.execute("SELECT id FROM decks WHERE language=?", (language,)).fetchone()[0]

    def add_card(
        self,
        front: str,
        back: str,
        *,
        example: str = "",
        source: str = "manual",
        tags: list[str] | None = None,
        en: str = "",
        now: datetime,
        language: str | None = None,
    ) -> int | None:
        """Add a new card; returns its id, or None if the front already exists in the deck."""
        if source not in SOURCES:
            raise ValueError(f"bad source {source}")
        with self.db:
            cur = self.db.execute(
                "INSERT OR IGNORE INTO cards (deck_id, front, back, example, source, tags, due, created, en)"
                " VALUES (?,?,?,?,?,?,?,?,?)",
                (self.deck_id(language), front.strip(), back.strip(), example, source,
                 ",".join(tags or []), _ts(now), _ts(now), en.strip()),
            )  # fmt: skip
        return cur.lastrowid if cur.rowcount else None

    @staticmethod
    def _card(r) -> Card:  # noqa: ANN001
        mem = MemState(r[7], r[8], r[9], _dt(r[10]), _dt(r[11]), r[12], r[13])
        return Card(
            r[0], r[1], r[2], r[3], r[4], r[5], [t for t in r[6].split(",") if t], mem, _dt(r[14]), r[15]
        )  # type: ignore[arg-type]

    _COLS = (
        "id, deck_id, front, back, example, source, tags, state, stability, difficulty, due,"
        " last_review, reps, lapses, created, en"
    )

    def get_card(self, card_id: int) -> Card | None:
        r = self.db.execute(f"SELECT {self._COLS} FROM cards WHERE id=?", (card_id,)).fetchone()
        return self._card(r) if r else None

    def all_cards(self) -> list[Card]:
        return [self._card(r) for r in self.db.execute(f"SELECT {self._COLS} FROM cards ORDER BY id")]

    def cards_missing_en(self, limit: int = 150) -> list[tuple[int, str]]:
        rows = self.db.execute("SELECT id, front FROM cards WHERE en='' ORDER BY id LIMIT ?", (limit,))
        return [(r[0], r[1]) for r in rows]

    def set_en(self, card_id: int, en: str) -> None:
        with self.db:
            self.db.execute("UPDATE cards SET en=? WHERE id=? AND en=''", (en.strip(), card_id))

    def practice_now(self, ids: list[int], now: datetime) -> int:
        """Make cards due right away, ahead of the rest (new ones become learning); returns the count."""
        first = self.db.execute("SELECT MIN(due) FROM cards WHERE state != ?", (NEW,)).fetchone()[0]
        due = _ts(min(now, _dt(first) or now) - timedelta(seconds=1))
        n = 0
        with self.db:
            for cid in dict.fromkeys(ids):
                cur = self.db.execute(
                    "UPDATE cards SET due=?, state=CASE WHEN state=? THEN ? ELSE state END WHERE id=?",
                    (due, NEW, LEARNING, cid),
                )
                n += cur.rowcount
        return n

    def due_cards(self, now: datetime, limit: int = 50) -> list[Card]:
        rows = self.db.execute(
            f"SELECT {self._COLS} FROM cards WHERE state != ? AND due <= ? ORDER BY due, id LIMIT ?",
            (NEW, _ts(now), limit),
        )
        return [self._card(r) for r in rows]

    def count_due(self, now: datetime) -> int:
        return self.db.execute(
            "SELECT COUNT(*) FROM cards WHERE state != ? AND due <= ?", (NEW, _ts(now))
        ).fetchone()[0]

    def new_cards(self, limit: int = 1) -> list[Card]:
        rows = self.db.execute(
            f"SELECT {self._COLS} FROM cards WHERE state = ? ORDER BY id LIMIT ?", (NEW, limit)
        )
        return [self._card(r) for r in rows]

    def save_review(self, card_id: int, mem: MemState, rating: int, day: date, now: datetime) -> None:
        with self.db:
            self.db.execute(
                "UPDATE cards SET state=?, stability=?, difficulty=?, due=?, last_review=?, reps=?, lapses=?"
                " WHERE id=?",
                (mem.state, mem.stability, mem.difficulty, _ts(mem.due), _ts(mem.last_review), mem.reps,  # type: ignore[arg-type]
                 mem.lapses, card_id),
            )  # fmt: skip
            self.db.execute(
                "INSERT INTO review_log (card_id, ts, day, rating) VALUES (?,?,?,?)",
                (card_id, _ts(now), day.isoformat(), rating),
            )

    def reviews_between(self, start: date, end: date) -> list[tuple[int, str, int]]:
        """(card_id, day, rating) for days in [start, end]."""
        rows = self.db.execute(
            "SELECT card_id, day, rating FROM review_log WHERE day BETWEEN ? AND ? ORDER BY id",
            (start.isoformat(), end.isoformat()),
        )
        return [(r[0], r[1], r[2]) for r in rows]

    # -- sessions ------------------------------------------------------------------------
    def add_session(
        self, day: date, minutes: float, xp: int = 0, skill: str = "read", reviews: int = 0, correct: int = 0
    ) -> int:
        if skill not in SKILLS:
            raise ValueError(f"bad skill {skill}")
        with self.db:
            cur = self.db.execute(
                "INSERT INTO sessions (day, minutes, xp, skill, reviews, correct) VALUES (?,?,?,?,?,?)",
                (day.isoformat(), minutes, xp, skill, reviews, correct),
            )
        return cur.lastrowid  # type: ignore[return-value]

    def sessions_between(self, start: date, end: date) -> list[dict]:
        rows = self.db.execute(
            "SELECT day, minutes, xp, skill, reviews, correct FROM sessions WHERE day BETWEEN ? AND ?"
            " ORDER BY id",
            (start.isoformat(), end.isoformat()),
        )
        return [
            {"day": date.fromisoformat(r[0]), "minutes": r[1], "xp": r[2], "skill": r[3],
             "reviews": r[4], "correct": r[5]}
            for r in rows
        ]  # fmt: skip

    def minutes_on(self, day: date) -> float:
        return self.db.execute(
            "SELECT COALESCE(SUM(minutes), 0) FROM sessions WHERE day=?", (day.isoformat(),)
        ).fetchone()[0]

    # -- streak / levels / known words ---------------------------------------------------
    def get_streak(self) -> StreakState:
        r = self.db.execute("SELECT current, best, freezes, last_day FROM streak WHERE id=1").fetchone()
        if not r:
            return StreakState()
        return StreakState(r[0], r[1], r[2], date.fromisoformat(r[3]) if r[3] else None)

    def save_streak(self, st: StreakState) -> None:
        with self.db:
            self.db.execute(
                "INSERT INTO streak VALUES (1,?,?,?,?) ON CONFLICT(id) DO UPDATE SET"
                " current=excluded.current, best=excluded.best,"
                " freezes=excluded.freezes, last_day=excluded.last_day",
                (st.current, st.best, st.freezes, st.last_day.isoformat() if st.last_day else None),
            )

    def has_levels(self) -> bool:
        """True once a placement (or any level) has been saved."""
        return self.db.execute("SELECT 1 FROM levels LIMIT 1").fetchone() is not None

    def get_levels(self) -> dict[str, str]:
        out = dict.fromkeys(SKILLS, "A1")
        out.update(dict(self.db.execute("SELECT skill, cefr FROM levels").fetchall()))
        return out

    def set_level(self, skill: str, cefr: str) -> None:
        if skill not in SKILLS or cefr not in CEFR:
            raise ValueError("bad skill or CEFR level")
        with self.db:
            self.db.execute(
                "INSERT INTO levels VALUES (?,?) ON CONFLICT(skill) DO UPDATE SET cefr=excluded.cefr",
                (skill, cefr),
            )

    def add_known_words(self, words: list[str]) -> None:
        with self.db:
            self.db.executemany(
                "INSERT OR IGNORE INTO known_words VALUES (?)", [(w.casefold().strip(),) for w in words]
            )

    def known_words(self) -> set[str]:
        """Words the learner has: explicit known list plus every card front and back."""
        out = {r[0] for r in self.db.execute("SELECT word FROM known_words")}
        for front, back in self.db.execute("SELECT front, back FROM cards"):
            out.add(front.casefold())
            out.add(back.casefold())
        return out
