"""Parking spots in the data dir (``parking.db``): one row per spot, history kept for ``keep_days``."""

from __future__ import annotations

import time
from dataclasses import dataclass
from pathlib import Path

from ..util.db import connect

BUSY_TIMEOUT_MS = 5000
COLS = "id, ts, lat, lon, acc, address, left_ts"


@dataclass(frozen=True)
class Spot:
    id: int
    ts: float
    lat: float
    lon: float
    acc: float | None
    address: str
    left_ts: float | None


class ParkingStore:
    def __init__(self, path: Path | str, keep_days: float = 30) -> None:
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.keep_days = keep_days
        self._db = connect(str(path), timeout=BUSY_TIMEOUT_MS / 1000)
        self._db.execute(f"PRAGMA busy_timeout={BUSY_TIMEOUT_MS}")
        if str(path) != ":memory:":
            self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute(
            "CREATE TABLE IF NOT EXISTS spots (id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, "
            "lat REAL NOT NULL, lon REAL NOT NULL, acc REAL, address TEXT NOT NULL DEFAULT '', left_ts REAL)"
        )
        self._db.commit()

    @staticmethod
    def _spot(r) -> Spot:
        return Spot(*r[:7])

    def add(self, ts: float, lat: float, lon: float, acc: float | None) -> Spot:
        with self._db.lock:
            cur = self._db.execute(
                "INSERT INTO spots (ts, lat, lon, acc) VALUES (?,?,?,?)", (ts, lat, lon, acc)
            )
            self._db.execute("DELETE FROM spots WHERE ts < ?", (ts - self.keep_days * 86400,))
            self._db.commit()
        return Spot(int(cur.lastrowid or 0), ts, lat, lon, acc, "", None)

    def latest(self) -> Spot | None:
        r = self._db.execute(f"SELECT {COLS} FROM spots ORDER BY ts DESC, id DESC LIMIT 1").fetchone()
        return self._spot(r) if r else None

    def history(self, limit: int = 10) -> list[Spot]:
        rows = self._db.execute(
            f"SELECT {COLS} FROM spots ORDER BY ts DESC, id DESC LIMIT ?",
            (limit,),
        ).fetchall()
        return [self._spot(r) for r in rows]

    def set_address(self, spot_id: int, address: str) -> None:
        self._db.execute("UPDATE spots SET address=? WHERE id=?", (address, spot_id))
        self._db.commit()

    def mark_left(self, ts: float) -> bool:
        """Marks the latest spot as left (the car drives off); False when none or already left."""
        s = self.latest()
        if s is None or s.left_ts is not None:
            return False
        self._db.execute("UPDATE spots SET left_ts=? WHERE id=?", (ts, s.id))
        self._db.commit()
        return True

    def clear(self) -> int:
        n = self._db.execute("DELETE FROM spots").rowcount
        self._db.commit()
        return n

    def close(self) -> None:
        self._db.close()


def take_own_spots(store: ParkingStore, shared: Path, me: str) -> int:
    """Move the spots `me` parked at from the former shared file into the own store, so that nobody else's
    Jarvis finds them there. The others' spots wait for their own instances; ones past `keep_days` go."""
    if not shared.is_file():
        return 0
    src = connect(str(shared), timeout=BUSY_TIMEOUT_MS / 1000)
    try:
        src.execute("PRAGMA secure_delete=ON")
        cols = {r[1] for r in src.execute("PRAGMA table_info(spots)").fetchall()}
        if "by_instance" not in cols:
            return 0
        rows = src.execute(
            "SELECT ts, lat, lon, acc, address, left_ts FROM spots WHERE by_instance=?", (me,)
        ).fetchall()
        for r in rows:  # a start that was cut off in between must not double them
            store._db.execute(
                "INSERT INTO spots (ts, lat, lon, acc, address, left_ts) SELECT ?,?,?,?,?,? "
                "WHERE NOT EXISTS (SELECT 1 FROM spots WHERE ts=? AND lat=? AND lon=?)",
                (*r, *r[:3]),
            )
        store._db.commit()
        src.execute("DELETE FROM spots WHERE by_instance=?", (me,))
        src.execute("DELETE FROM spots WHERE ts < ?", (time.time() - store.keep_days * 86400,))
        src.commit()
        return len(rows)
    finally:
        src.close()
