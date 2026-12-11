"""Snooze and dismiss for the action inbox, stored per instance (in `app.db`).

Every inbox item has a stable key (its `id`, e.g. ``money:settle:EUR:bob``) and a fingerprint of its content
(`fp`; default: a hash of kind + title + body). *Snoozed* hides the item until a time. *Dismissed* hides it
until its fingerprint changes (the settle-up amount changes, a new expense is added, ...). Items from any
source get both automatically, so a new kind needs no extra code."""

from __future__ import annotations

import hashlib
import sqlite3
import time
from collections.abc import Callable
from datetime import date, datetime, timedelta
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS inbox_state (
    item_id TEXT PRIMARY KEY,
    state TEXT NOT NULL,        -- snoozed | dismissed
    until REAL,                 -- snoozed: epoch seconds
    fp TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL DEFAULT '',
    created REAL NOT NULL
);
"""
PRESETS = ("later_today", "tomorrow", "next_week")
ALIASES = {"later": "later_today", "today": "later_today", "week": "next_week", "nextweek": "next_week"}
KEEP_DAYS = 90
CONTROLS = ["snooze", "dismiss"]


def fingerprint(item: dict[str, Any]) -> str:
    """The item's own `fp` when the source gives one, else a hash of what the user reads."""
    if item.get("fp") not in (None, ""):
        return str(item["fp"])
    raw = f"{item.get('kind', '')}|{item.get('title', '')}|{item.get('body', '')}"
    return hashlib.sha1(raw.encode()).hexdigest()[:16]  # noqa: S324 - not a security use


def preset_time(preset: str, now: float) -> float | None:
    """`later_today` (+3 h, else tomorrow 08:00), `tomorrow` (08:00), `next_week` (next Monday 08:00)."""
    cur = datetime.fromtimestamp(now).astimezone()
    morning = cur.replace(hour=8, minute=0, second=0, microsecond=0)
    if preset == "later_today":
        later = cur + timedelta(hours=3)
        return (later if later.date() == cur.date() else morning + timedelta(days=1)).timestamp()
    if preset == "tomorrow":
        return (morning + timedelta(days=1)).timestamp()
    if preset == "next_week":
        return (morning + timedelta(days=7 - cur.weekday())).timestamp()
    return None


def parse_when(value: Any, now: float) -> float | None:
    """A preset name, `YYYY-MM-DD` (08:00 that day) or epoch seconds in the future; None = not understood."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value) if value > now else None
    text = str(value).strip().lower().replace(" ", "_")
    text = ALIASES.get(text, text)
    if text in PRESETS:
        return preset_time(text, now)
    try:
        day = date.fromisoformat(text)
    except ValueError:
        return None
    at = datetime(day.year, day.month, day.day, 8).astimezone().timestamp()
    return at if at > now else None


class InboxState:
    def __init__(self, db: sqlite3.Connection, clock: Callable[[], float] = time.time) -> None:
        self._db = db
        self.clock = clock
        db.executescript(SCHEMA)
        db.commit()

    def snooze(self, item: dict[str, Any], until: float) -> None:
        self._put(item, "snoozed", until)

    def dismiss(self, item: dict[str, Any]) -> None:
        self._put(item, "dismissed", None)

    def restore(self, item_id: str) -> bool:
        cur = self._db.execute("DELETE FROM inbox_state WHERE item_id = ?", (item_id,))
        self._db.commit()
        return cur.rowcount > 0

    def _put(self, item: dict[str, Any], state: str, until: float | None) -> None:
        self._db.execute(
            "INSERT OR REPLACE INTO inbox_state (item_id, state, until, fp, kind, title, created) "
            "VALUES (?,?,?,?,?,?,?)",
            (
                item["id"],
                state,
                until,
                fingerprint(item),
                item.get("kind", ""),
                item.get("title", ""),
                self.clock(),
            ),
        )
        self._db.commit()

    def split(self, items: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """(visible, snoozed): hidden items drop out; an expired snooze or new fingerprint brings one back."""
        now = self.clock()
        rows = {r[0]: r for r in self._db.execute("SELECT item_id, state, until, fp FROM inbox_state")}
        visible: list[dict[str, Any]] = []
        snoozed: list[dict[str, Any]] = []
        stale: list[tuple[str]] = []
        for it in items:
            row = rows.get(it["id"])
            if row is None:
                visible.append(it)
            elif row[1] == "snoozed" and row[2] is not None and row[2] > now:
                snoozed.append({**it, "until": row[2]})
            elif row[1] == "dismissed" and row[3] == fingerprint(it):
                continue
            else:
                stale.append((it["id"],))  # snooze over, or the content changed: it is back
                visible.append(it)
        self._db.executemany("DELETE FROM inbox_state WHERE item_id = ?", stale)
        self._db.execute("DELETE FROM inbox_state WHERE created < ?", (now - KEEP_DAYS * 86400,))
        self._db.commit()
        return visible, snoozed
