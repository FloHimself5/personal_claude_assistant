"""Tells the open app that shared data changed (`/events`: ``data.changed``), whoever wrote it.

The two instances share SQLite files but no process, so each one watches the files itself: ``PRAGMA
data_version`` on an own read-only connection is a cheap local check (no query, no network) that moves with
every commit of any other connection, the partner's instance included. Only then the rows of an area are read
and compared, so a change to something else in the same file sends nothing. Nothing is looked at while no app
is connected; the app reloads by itself when it connects."""

from __future__ import annotations

import asyncio
import logging
import sqlite3
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

from ..util.db import read_only_uri

log = logging.getLogger("assistant")

EVENT = "data.changed"
POLL_SECONDS = 2.0
KITCHEN_AREAS = {
    "shopping": "SELECT id, product_id, text, qty, unit, added_by FROM shopping WHERE checked=0 ORDER BY id",
    "stock": "SELECT * FROM stock ORDER BY id",
}
MEALPLAN_AREAS = {"mealplan": "SELECT week, status, days, short_by FROM plans ORDER BY week"}
US_AREAS = {
    "presence": "SELECT owner, state, eta_min, paused_until FROM presence WHERE visible_to='both' ORDER BY 1"
}


class DbWatch:
    """One SQLite file and the areas (name -> SELECT) the app shows from it."""

    def __init__(self, path: Path, areas: dict[str, str]) -> None:
        self.path, self.areas = Path(path), dict(areas)
        self._db: sqlite3.Connection | None = None
        self._version: int | None = None
        self._seen: dict[str, int] = {}

    def changed(self) -> set[str]:
        """The areas that differ from the last call (the first call only looks)."""
        try:
            if self._db is None:
                if not self.path.is_file():  # not made yet: whatever it holds later is a change
                    self._seen = {a: hash(()) for a in self.areas}
                    return set()
                self._db = sqlite3.connect(read_only_uri(self.path), uri=True, timeout=0.2)
            version = self._db.execute("PRAGMA data_version").fetchone()[0]
            if version == self._version:
                return set()
            now = {a: hash(tuple(self._db.execute(sql).fetchall())) for a, sql in self.areas.items()}
        except sqlite3.Error as e:  # locked or being replaced: the next round looks again
            log.debug("live refresh: %s: %s", self.path.name, e)
            self.close()
            return set()
        out = {a for a, h in now.items() if a in self._seen and self._seen[a] != h}
        self._version, self._seen = version, now
        return out

    def close(self) -> None:
        if self._db is not None:
            self._db.close()
        self._db = self._version = None


class LiveRefresh:
    def __init__(
        self, watches: Iterable[DbWatch], channel: Callable[[], Any], every: float = POLL_SECONDS
    ) -> None:
        self.watches, self.channel, self.every = list(watches), channel, every

    def poll(self) -> list[str]:
        """Look once and tell the connected apps; returns the areas that changed."""
        ch = self.channel()
        if ch is None or not ch.has_listeners():
            return []
        areas = sorted({a for w in self.watches for a in w.changed()})
        if areas:
            ch.broadcast(EVENT, {"areas": areas})
        return areas

    async def run(self, stop: asyncio.Event) -> None:
        for (
            w
        ) in self.watches:  # the state at the start: a change before the first look with an app is one too
            w.changed()
        while not stop.is_set():
            self.poll()
            try:
                await asyncio.wait_for(stop.wait(), self.every)
            except TimeoutError:
                pass

    def close(self) -> None:
        for w in self.watches:
            w.close()
