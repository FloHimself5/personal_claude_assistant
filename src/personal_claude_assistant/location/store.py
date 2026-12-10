"""SQLite tables ``locations`` (points) and ``location_events`` (zone enter/leave) in the state db."""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from pathlib import Path

from .owntracks import Point


@dataclass(frozen=True)
class ZoneEvent:
    ts: float
    kind: str  # "arrived" | "left"
    zone: str
    source: str = "zone"  # "zone" (config/waypoint circles, inregions) | "transition"


class LocationStore:
    def __init__(self, path: Path | str) -> None:
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(str(path), check_same_thread=False)
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.executescript(
            """
            CREATE TABLE IF NOT EXISTS locations (
                ts REAL NOT NULL, lat REAL NOT NULL, lon REAL NOT NULL, acc REAL, alt REAL, vel REAL,
                batt INTEGER, conn TEXT, trigger TEXT, regions TEXT NOT NULL DEFAULT '[]'
            );
            CREATE INDEX IF NOT EXISTS locations_ts ON locations (ts);
            CREATE TABLE IF NOT EXISTS location_events (
                ts REAL NOT NULL, kind TEXT NOT NULL, zone TEXT NOT NULL, source TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS location_events_ts ON location_events (ts);
            """
        )
        self._db.commit()

    def add(self, p: Point) -> None:
        self._db.execute(
            "INSERT INTO locations (ts, lat, lon, acc, alt, vel, batt, conn, trigger, regions)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (p.ts, p.lat, p.lon, p.acc, p.alt, p.vel, p.batt, p.conn, p.trigger, json.dumps(p.regions)),
        )
        self._db.commit()

    def add_event(self, e: ZoneEvent) -> None:
        self._db.execute(
            "INSERT INTO location_events (ts, kind, zone, source) VALUES (?, ?, ?, ?)",
            (e.ts, e.kind, e.zone, e.source),
        )
        self._db.commit()

    @staticmethod
    def _point(r: tuple) -> Point:
        return Point(r[0], r[1], r[2], r[3], r[4], r[5], r[6], r[7], r[8], json.loads(r[9] or "[]"))

    def latest(self) -> Point | None:
        r = self._db.execute(
            "SELECT ts, lat, lon, acc, alt, vel, batt, conn, trigger, regions FROM locations"
            " ORDER BY ts DESC LIMIT 1"
        ).fetchone()
        return self._point(r) if r else None

    def between(self, start: float, end: float) -> list[Point]:
        rows = self._db.execute(
            "SELECT ts, lat, lon, acc, alt, vel, batt, conn, trigger, regions FROM locations"
            " WHERE ts >= ? AND ts < ? ORDER BY ts",
            (start, end),
        ).fetchall()
        return [self._point(r) for r in rows]

    def events_between(self, start: float, end: float) -> list[ZoneEvent]:
        rows = self._db.execute(
            "SELECT ts, kind, zone, source FROM location_events WHERE ts >= ? AND ts < ? ORDER BY ts",
            (start, end),
        ).fetchall()
        return [ZoneEvent(*r) for r in rows]

    def count(self) -> int:
        return self._db.execute("SELECT COUNT(*) FROM locations").fetchone()[0]

    def prune(self, before: float) -> int:
        n = self._db.execute("DELETE FROM locations WHERE ts < ?", (before,)).rowcount
        n += self._db.execute("DELETE FROM location_events WHERE ts < ?", (before,)).rowcount
        self._db.commit()
        return n

    def close(self) -> None:
        self._db.close()
