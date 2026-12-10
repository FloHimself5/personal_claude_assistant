"""SQLite day cache (state.db, one row per day) and the service that fills it from the provider."""

from __future__ import annotations

import asyncio
import json
import sqlite3
import time
from collections.abc import Callable
from datetime import date, datetime, timedelta, tzinfo
from pathlib import Path
from typing import Any, Protocol

from .models import DaySummary


class HealthProvider(Protocol):
    async def fetch(self, start: date, end: date) -> list[DaySummary]: ...


class HealthStore:
    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(path, check_same_thread=False)
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute(
            "CREATE TABLE IF NOT EXISTS health_days ("
            "date TEXT PRIMARY KEY, data TEXT NOT NULL, fetched_at REAL NOT NULL)"
        )
        self._db.commit()

    def put(self, day: DaySummary, fetched_at: float | None = None) -> None:
        self._db.execute(
            "INSERT OR REPLACE INTO health_days (date, data, fetched_at) VALUES (?, ?, ?)",
            (day.date, json.dumps(day.to_dict()), fetched_at if fetched_at is not None else time.time()),
        )
        self._db.commit()

    def get_range(self, start: str, end: str) -> dict[str, tuple[DaySummary, float]]:
        rows = self._db.execute(
            "SELECT date, data, fetched_at FROM health_days WHERE date BETWEEN ? AND ?", (start, end)
        ).fetchall()
        return {d: (DaySummary.from_dict(json.loads(js)), ts) for d, js, ts in rows}

    def invalidate(self, dates: list[str]) -> None:
        """Drop cached rows so the service re-reads them from the provider."""
        self._db.executemany("DELETE FROM health_days WHERE date = ?", [(d,) for d in dates])
        self._db.commit()

    def prune(self, before: str) -> int:
        """Drop cached days older than `before` (YYYY-MM-DD); the archive keeps the real data."""
        n = self._db.execute("DELETE FROM health_days WHERE date < ?", (before,)).rowcount
        self._db.commit()
        return n

    def close(self) -> None:
        self._db.close()


CACHE_DAYS = 16
"""The day cache only needs the longest window read from it (context: 15 days)."""


class HealthService:
    """Last-N-days view: past days come from the cache once fetched; today and yesterday are
    re-fetched when older than `refresh_minutes` (late syncs, last night's sleep)."""

    def __init__(
        self,
        store: HealthStore,
        provider: HealthProvider,
        *,
        tz: tzinfo | None = None,
        refresh_minutes: int = 30,
        clock: Callable[[], float] = time.time,
        archive: Any = None,
        intraday_days: int = 90,
        stages_days: int = 365,
    ) -> None:
        self.store = store
        self.archive = archive
        """health.archive.HealthArchive (long-term data, export, health_query, dashboard); may be None."""
        self.provider = provider
        self.tz = tz
        self.refresh_s = refresh_minutes * 60
        self.clock = clock
        self._lock = asyncio.Lock()
        self.intraday_days = intraday_days
        self.stages_days = stages_days
        self._pruned_on: date | None = None

    def prune(self) -> None:
        """Once per day (first use): retention for archive detail and the day cache."""
        today = self.today()
        if self._pruned_on == today:
            return
        self._pruned_on = today
        self.store.prune((today - timedelta(days=CACHE_DAYS)).isoformat())
        if self.archive is not None:

            def cut(d: int) -> int:
                return int(
                    datetime.combine(today - timedelta(days=d), datetime.min.time(), self.tz).timestamp()
                )

            self.archive.prune(cut(self.intraday_days), cut(self.stages_days))

    def today(self) -> date:
        return datetime.fromtimestamp(self.clock(), self.tz).date()

    async def days(self, n: int) -> list[DaySummary]:
        """Oldest first, `n` days ending today; days without data are left out."""
        n = max(1, min(n, 60))
        end = self.today()
        start = end - timedelta(days=n - 1)
        async with self._lock:
            try:
                self.prune()
            except Exception:  # retention must never break a read
                pass
            cached = self.store.get_range(start.isoformat(), end.isoformat())
            now = self.clock()
            need = []
            for i in range(n):
                d = (start + timedelta(days=i)).isoformat()
                recent = d >= (end - timedelta(days=1)).isoformat()
                if d not in cached or (recent and now - cached[d][1] > self.refresh_s):
                    need.append(d)
            if need:
                fetched = {x.date: x for x in await self.provider.fetch(date.fromisoformat(need[0]), end)}
                for d in need:  # empty placeholder rows stop re-fetching days without data
                    self.store.put(fetched.get(d) or DaySummary(date=d), now)
                cached = self.store.get_range(start.isoformat(), end.isoformat())
        return [cached[d][0] for d in sorted(cached) if not cached[d][0].empty]
