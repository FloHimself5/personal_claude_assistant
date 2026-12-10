"""SQLite tables in the state db: ``locations`` (points), ``location_events`` (zone enter/leave) and
``location_zones`` (saved places, e.g. home, set by the user; they override config zones of the same name)."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from personal_claude_assistant.util.db import connect as locked_connect

from .owntracks import Point
from .zones import Zone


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
        self._db = locked_connect(str(path))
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
            CREATE TABLE IF NOT EXISTS location_zones (
                name TEXT NOT NULL UNIQUE COLLATE NOCASE, lat REAL NOT NULL, lon REAL NOT NULL,
                radius_m REAL NOT NULL, source TEXT NOT NULL DEFAULT 'user', updated_at REAL NOT NULL
            );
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

    def zones(self) -> list[Zone]:
        rows = self._db.execute(
            "SELECT name, lat, lon, radius_m, source FROM location_zones ORDER BY name COLLATE NOCASE"
        ).fetchall()
        return [Zone(*r) for r in rows]

    def save_zone(self, z: Zone, ts: float) -> None:
        """Insert or replace (by name, case-insensitive)."""
        self._db.execute("DELETE FROM location_zones WHERE name = ?", (z.name,))
        self._db.execute(
            "INSERT INTO location_zones (name, lat, lon, radius_m, source, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (z.name, z.lat, z.lon, z.radius_m, z.source, ts),
        )
        self._db.commit()

    def remove_zone(self, name: str) -> bool:
        n = self._db.execute("DELETE FROM location_zones WHERE name = ?", (name,)).rowcount
        self._db.commit()
        return n > 0

    def count(self) -> int:
        return self._db.execute("SELECT COUNT(*) FROM locations").fetchone()[0]

    def prune(self, before: float) -> int:
        n = self._db.execute("DELETE FROM locations WHERE ts < ?", (before,)).rowcount
        n += self._db.execute("DELETE FROM location_events WHERE ts < ?", (before,)).rowcount
        self._db.commit()
        return n

    def close(self) -> None:
        self._db.close()
