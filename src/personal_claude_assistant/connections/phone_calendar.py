"""`data/calendar_phone.db`: calendar snapshots posted by the phone (one replace per calendar).

Only a window (default -1/+30 days) is kept, never history (P03). Notes and attendees are stored only
when the user allowed them in the calendar settings (P02)."""

from __future__ import annotations

import json
import sqlite3
import time
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass
from datetime import date, datetime, timedelta, tzinfo
from pathlib import Path
from typing import Any

from ..calendar_g.client import Event, _sort_key, display_name

MAX_EVENTS = 5000
MAX_TEXT = 500


class SyncError(ValueError):
    pass


def _when(v: Any, tz: tzinfo, all_day: bool) -> datetime | date:
    """ISO datetime/date string or epoch milliseconds -> aware datetime (or a date for all-day)."""
    try:
        if isinstance(v, int | float) and not isinstance(v, bool):
            dt = datetime.fromtimestamp(v / 1000, tz)
            return dt.date() if all_day else dt
        s = str(v).strip().replace("Z", "+00:00")
        if all_day:
            return date.fromisoformat(s[:10])
        if len(s) == 10:
            return date.fromisoformat(s)
        dt = datetime.fromisoformat(s)
        return dt.astimezone(tz) if dt.tzinfo else dt.replace(tzinfo=tz)
    except (ValueError, OverflowError, OSError):
        raise SyncError(f"bad time value {str(v)[:40]!r}") from None


def _iso(x: datetime | date) -> str:
    return x.isoformat()


def _text(v: Any, cap: int = MAX_TEXT) -> str:
    return str(v or "").strip()[:cap]


@dataclass(frozen=True)
class CalendarInfo:
    id: str
    name: str
    color: str
    account: str
    events: int

    @property
    def shown(self) -> str:
        """The name for agenda lines (chat, the model): no address, see `display_name`."""
        return display_name(self.name, primary=self.name.strip().lower() == self.account.strip().lower())


class PhoneCalendarStore:
    def __init__(
        self,
        path: Path,
        tz: tzinfo,
        clock: Callable[[], float] = time.time,
        past_days: int = 1,
        future_days: int = 30,
    ) -> None:
        self.path, self.tz, self.clock = path, tz, clock
        self.past_days, self.future_days = past_days, future_days
        path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._db()) as db:
            db.executescript(
                """
                CREATE TABLE IF NOT EXISTS calendars(
                    id TEXT PRIMARY KEY, name TEXT, color TEXT, account TEXT);
                CREATE TABLE IF NOT EXISTS events(
                    cal_id TEXT, id TEXT, start TEXT, end TEXT, start_ts REAL, end_ts REAL, all_day INTEGER,
                    title TEXT, location TEXT, notes TEXT, attendees TEXT, PRIMARY KEY(cal_id, id));
                CREATE INDEX IF NOT EXISTS events_ts ON events(start_ts, end_ts);
                CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT);
                """
            )
            db.commit()

    def _db(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.path)
        db.row_factory = sqlite3.Row
        return db

    # -- ingest ----------------------------------------------------------------------------------

    def window(self, spec: Any = None) -> tuple[datetime, datetime]:
        """[start, end) in local time; a phone-sent window may only shrink the configured one."""
        past, future = self.past_days, self.future_days
        if isinstance(spec, dict):
            for key, cur in (("past_days", past), ("future_days", future)):
                v = spec.get(key)
                if isinstance(v, int) and not isinstance(v, bool) and 0 <= v <= cur:
                    if key == "past_days":
                        past = v
                    else:
                        future = v
        today = datetime.fromtimestamp(self.clock(), self.tz).date()  # the injected clock, not the wall clock
        first = today - timedelta(days=past)
        start = datetime(first.year, first.month, first.day, tzinfo=self.tz)
        last = today + timedelta(days=future + 1)
        return start, datetime(last.year, last.month, last.day, tzinfo=self.tz)

    def sync(
        self, payload: dict[str, Any], *, notes: bool = False, attendees: bool = False
    ) -> dict[str, int]:
        """Replace the events of every calendar in `payload`; returns {calendars, events, dropped}."""
        cals = payload.get("calendars")
        if not isinstance(cals, list):
            raise SyncError("calendars must be a list")
        start, end = self.window(payload.get("window"))
        s_ts, e_ts = start.timestamp(), end.timestamp()
        parsed: list[tuple[dict[str, Any], list[tuple]]] = []
        total = dropped = 0
        for c in cals:
            if not isinstance(c, dict) or not c.get("id"):
                raise SyncError("each calendar needs an id")
            cid = _text(c["id"], 200)
            rows: list[tuple] = []
            for e in c.get("events") or []:
                if not isinstance(e, dict) or not e.get("id"):
                    raise SyncError("each event needs an id")
                all_day = bool(e.get("all_day"))
                st = _when(e.get("start"), self.tz, all_day)
                en = _when(e.get("end") if e.get("end") is not None else e.get("start"), self.tz, all_day)
                if all_day and en <= st:
                    en = st + timedelta(days=1)  # type: ignore[operator]
                a, b = _ts(st, self.tz), _ts(en, self.tz)
                if b <= s_ts or a >= e_ts:
                    dropped += 1
                    continue
                att = e.get("attendees") if attendees and isinstance(e.get("attendees"), list) else None
                rows.append(
                    (
                        cid,
                        _text(e["id"], 200),
                        _iso(st),
                        _iso(en),
                        a,
                        b,
                        int(all_day),
                        _text(e.get("title")) or "(no title)",
                        _text(e.get("location")),
                        _text(e.get("notes"), 2000) if notes else "",
                        json.dumps([_text(x, 100) for x in att[:50]]) if att else "",
                    )
                )
            total += len(rows)
            if total > MAX_EVENTS:
                raise SyncError("too many events")
            parsed.append((c, rows))
        with closing(self._db()) as db:
            for c, rows in parsed:
                cid = _text(c["id"], 200)
                db.execute(
                    "INSERT OR REPLACE INTO calendars VALUES(?,?,?,?)",
                    (
                        cid,
                        _text(c.get("name"), 100) or cid,
                        _text(c.get("color"), 20),
                        _text(c.get("account"), 100),
                    ),
                )
                db.execute("DELETE FROM events WHERE cal_id=?", (cid,))
                db.executemany("INSERT OR REPLACE INTO events VALUES(?,?,?,?,?,?,?,?,?,?,?)", rows)
            for rid in payload.get("removed") or []:
                db.execute("DELETE FROM events WHERE cal_id=?", (str(rid),))
                db.execute("DELETE FROM calendars WHERE id=?", (str(rid),))
            db.execute("DELETE FROM events WHERE end_ts<=? OR start_ts>=?", (s_ts, e_ts))
            db.execute("INSERT OR REPLACE INTO meta VALUES('last_sync', ?)", (str(self.clock()),))
            db.commit()
        return {"calendars": len(parsed), "events": total, "dropped": dropped}

    # -- read ------------------------------------------------------------------------------------

    def last_sync(self) -> float | None:
        with closing(self._db()) as db:
            row = db.execute("SELECT v FROM meta WHERE k='last_sync'").fetchone()
        return float(row["v"]) if row else None

    def calendars(self) -> list[CalendarInfo]:
        with closing(self._db()) as db:
            rows = db.execute(
                "SELECT c.*, (SELECT COUNT(*) FROM events e WHERE e.cal_id=c.id) AS n "
                "FROM calendars c ORDER BY name"
            ).fetchall()
        return [CalendarInfo(r["id"], r["name"], r["color"], r["account"], r["n"]) for r in rows]

    def _event(self, r: sqlite3.Row, names: dict[str, str]) -> Event:
        all_day = bool(r["all_day"])
        st: datetime | date
        en: datetime | date
        if all_day:
            st, en = date.fromisoformat(r["start"]), date.fromisoformat(r["end"])
        else:
            st = datetime.fromisoformat(r["start"]).astimezone(self.tz)
            en = datetime.fromisoformat(r["end"]).astimezone(self.tz)
        return Event(
            r["id"], r["cal_id"], names.get(r["cal_id"], r["cal_id"]), r["title"], st, en, r["location"]
        )

    def events(self, start: datetime, end: datetime) -> list[Event]:
        names = {c.id: c.shown for c in self.calendars()}
        with closing(self._db()) as db:
            rows = db.execute(
                "SELECT * FROM events WHERE end_ts>? AND start_ts<?", (start.timestamp(), end.timestamp())
            ).fetchall()
        return sorted((self._event(r, names) for r in rows), key=lambda e: _sort_key(e, self.tz))

    def get_event(self, event_id: str) -> Event | None:
        names = {c.id: c.shown for c in self.calendars()}
        with closing(self._db()) as db:
            r = db.execute("SELECT * FROM events WHERE id=?", (event_id,)).fetchone()
        return self._event(r, names) if r else None

    def resolve_calendar(self, name: str | None) -> CalendarInfo:
        cals = self.calendars()
        if not cals:
            raise SyncError("no phone calendars known yet")
        if not name:
            return cals[0]
        n = name.strip().lower()
        for c in cals:
            if n in (c.id.lower(), c.name.lower(), c.shown.lower()):
                return c
        raise SyncError(f"unknown calendar {name!r} (known: {', '.join(c.shown for c in cals)})")

    def has_data(self) -> bool:
        return self.last_sync() is not None

    def clear(self) -> None:
        with closing(self._db()) as db:
            db.executescript("DELETE FROM events; DELETE FROM calendars; DELETE FROM meta;")
            db.commit()
            db.execute("VACUUM")


def _ts(x: datetime | date, tz: tzinfo) -> float:
    if isinstance(x, datetime):
        return x.timestamp()
    return datetime(x.year, x.month, x.day, tzinfo=tz).timestamp()
