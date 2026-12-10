"""Long-term health archive: ``<data_dir>/health/health.db``. Day summaries are kept; intraday detail is
pruned by ``prune`` (health.retention).

Both providers write here (source ``app`` = companion app / Health Connect, ``zepp`` = Zepp cloud). Every
write is an idempotent upsert keyed by (source, date/start/ts). Reads prefer ``app`` over ``zepp`` per day."""

from __future__ import annotations

import json
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from personal_claude_assistant.util.db import connect as locked_connect

from .models import DaySummary, Workout

SOURCES = ("app", "zepp")
"""Preference order when both have a day."""
BUCKET_S = 300

DAY_COLS = (
    "sleep_min",
    "deep_min",
    "light_min",
    "rem_min",
    "awake_min",
    "bed_ts",
    "wake_ts",
    "resting_hr",
    "avg_hr",
    "max_hr",
    "steps",
    "distance_m",
    "active_kcal",
    "spo2_avg",
    "weight_kg",
    "stress_avg",
    "pai",
)
_MODEL = {"active_kcal": "kcal", "spo2_avg": "spo2"}
"""archive column -> DaySummary field where the names differ."""

SCHEMA = f"""
CREATE TABLE IF NOT EXISTS days (
    date TEXT NOT NULL, source TEXT NOT NULL,
    {", ".join(f"{c} REAL" for c in DAY_COLS)},
    updated_at REAL NOT NULL, PRIMARY KEY (date, source));
CREATE TABLE IF NOT EXISTS sleep_sessions (
    source TEXT NOT NULL, start INTEGER NOT NULL, "end" INTEGER NOT NULL, date TEXT,
    stages TEXT NOT NULL DEFAULT '[]', updated_at REAL NOT NULL, PRIMARY KEY (source, start));
CREATE TABLE IF NOT EXISTS exercises (
    source TEXT NOT NULL, start INTEGER NOT NULL, "end" INTEGER, date TEXT NOT NULL, type TEXT NOT NULL,
    minutes INTEGER NOT NULL, kcal INTEGER, avg_hr INTEGER, distance_m INTEGER, updated_at REAL NOT NULL,
    PRIMARY KEY (source, start));
CREATE INDEX IF NOT EXISTS exercises_date ON exercises (date);
CREATE TABLE IF NOT EXISTS heart_rate_5min (
    source TEXT NOT NULL, ts INTEGER NOT NULL, avg REAL NOT NULL, min INTEGER NOT NULL, max INTEGER NOT NULL,
    n INTEGER, PRIMARY KEY (source, ts));
CREATE TABLE IF NOT EXISTS spo2 (
    source TEXT NOT NULL, ts INTEGER NOT NULL, value REAL NOT NULL, PRIMARY KEY (source, ts));
"""


@dataclass
class HrBucket:
    ts: int
    """Bucket start, epoch seconds (multiple of 300)."""
    avg: float
    min: int
    max: int
    n: int | None = None


def downsample_hr(samples: Iterable[tuple[int, float]], bucket: int = BUCKET_S) -> list[HrBucket]:
    """Raw (epoch s, bpm) samples -> one avg/min/max bucket per `bucket` seconds (oldest first)."""
    groups: dict[int, list[float]] = {}
    for ts, bpm in samples:
        groups.setdefault(int(ts) // bucket * bucket, []).append(float(bpm))
    return [
        HrBucket(t, round(sum(v) / len(v), 1), round(min(v)), round(max(v)), len(v))
        for t, v in sorted(groups.items())
    ]


@dataclass
class SleepSession:
    start: int
    end: int
    stages: list[dict[str, Any]]
    """[{"start", "end", "stage"}] (epoch s; stage awake|light|deep|rem|…) or a minutes summary."""
    date: str | None = None


class HealthArchive:
    def __init__(self, path: Path, clock: Callable[[], float] = time.time) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        self.clock = clock
        self._db = locked_connect(path)
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.executescript(SCHEMA)
        self._db.commit()

    def close(self) -> None:
        self._db.close()

    # ---- writes (idempotent upserts) ---------------------------------------------------------

    def upsert_day(self, day: DaySummary, source: str, *, commit: bool = True) -> None:
        """The day's row (all columns replaced) and its exercises (the day's list replaces the old one)."""
        now = self.clock()
        vals = [getattr(day, _MODEL.get(c, c)) for c in DAY_COLS]
        cols = ", ".join(DAY_COLS)
        self._db.execute(
            f"INSERT OR REPLACE INTO days (date, source, {cols}, updated_at) "
            f"VALUES (?, ?, {', '.join('?' * len(DAY_COLS))}, ?)",
            (day.date, source, *vals, now),
        )
        self._db.execute("DELETE FROM exercises WHERE source = ? AND date = ?", (source, day.date))
        for w in day.workouts:
            self._db.execute(
                'INSERT OR REPLACE INTO exercises (source, start, "end", date, type, minutes, kcal, avg_hr, '
                "distance_m, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (source, w.start_ts, w.start_ts + w.minutes * 60, day.date, w.kind, w.minutes, w.kcal,
                 w.avg_hr, w.distance_m, now),
            )  # fmt: skip
        if source != "app" and day.bed_ts and day.wake_ts:  # Zepp: the session from the summary
            stages = {"deep_min": day.deep_min, "light_min": day.light_min, "rem_min": day.rem_min,
                      "awake_min": day.awake_min}  # fmt: skip
            self._put_sleep(source, SleepSession(day.bed_ts, day.wake_ts, [stages], day.date), now)
        if commit:
            self._db.commit()

    def upsert_days(self, days: Iterable[DaySummary], source: str) -> int:
        n = 0
        for d in days:
            self.upsert_day(d, source, commit=False)
            n += 1
        self._db.commit()
        return n

    def _put_sleep(self, source: str, s: SleepSession, now: float) -> None:
        self._db.execute(
            'INSERT OR REPLACE INTO sleep_sessions (source, start, "end", date, stages, updated_at) '
            "VALUES (?, ?, ?, ?, ?, ?)",
            (source, s.start, s.end, s.date, json.dumps(s.stages), now),
        )

    def upsert_sleep(self, sessions: Iterable[SleepSession], source: str) -> int:
        now, n = self.clock(), 0
        for s in sessions:
            self._put_sleep(source, s, now)
            n += 1
        self._db.commit()
        return n

    def upsert_hr(self, buckets: Iterable[HrBucket], source: str) -> int:
        rows = [(source, b.ts, b.avg, b.min, b.max, b.n) for b in buckets]
        self._db.executemany(
            "INSERT OR REPLACE INTO heart_rate_5min (source, ts, avg, min, max, n) VALUES (?, ?, ?, ?, ?, ?)",
            rows,
        )
        self._db.commit()
        return len(rows)

    def upsert_spo2(self, samples: Iterable[tuple[int, float]], source: str) -> int:
        rows = [(source, int(ts), float(v)) for ts, v in samples]
        self._db.executemany("INSERT OR REPLACE INTO spo2 (source, ts, value) VALUES (?, ?, ?)", rows)
        self._db.commit()
        return len(rows)

    # ---- reads --------------------------------------------------------------------------------

    def last_update(self, source: str) -> float | None:
        row = self._db.execute("SELECT MAX(updated_at) FROM days WHERE source = ?", (source,)).fetchone()
        return row[0] if row else None

    def day_rows(self, start: str, end: str, source: str | None = None) -> list[dict[str, Any]]:
        """Day rows (oldest first); without `source` one row per date, preferring app over zepp."""
        q = f"SELECT date, source, {', '.join(DAY_COLS)}, updated_at FROM days WHERE date BETWEEN ? AND ?"
        args: list[Any] = [start, end]
        if source:
            q += " AND source = ?"
            args.append(source)
        keys = ("date", "source", *DAY_COLS, "updated_at")
        rows = [dict(zip(keys, r, strict=True)) for r in self._db.execute(q, args).fetchall()]
        if source is None:
            best: dict[str, dict[str, Any]] = {}
            for r in rows:
                cur = best.get(r["date"])
                if cur is None or _rank(r["source"]) < _rank(cur["source"]):
                    best[r["date"]] = r
            rows = list(best.values())
        for r in rows:
            r["exercise_min"] = self._exercise_minutes(r["date"], r["source"])
        return sorted(rows, key=lambda r: (r["date"], r["source"]))

    def _exercise_minutes(self, day: str, source: str) -> int:
        row = self._db.execute(
            "SELECT COALESCE(SUM(minutes), 0) FROM exercises WHERE date = ? AND source = ?", (day, source)
        ).fetchone()
        return int(row[0])

    def summaries(self, start: str, end: str, source: str) -> list[DaySummary]:
        """Rows of one source as DaySummary (with workouts), for the app/auto providers."""
        out = []
        for r in self.day_rows(start, end, source):
            fields = {_MODEL.get(c, c): r[c] for c in DAY_COLS}
            fields = {k: (v if k == "weight_kg" or v is None else round(v)) for k, v in fields.items()}
            ws = self._db.execute(
                "SELECT start, type, minutes, distance_m, kcal, avg_hr FROM exercises "
                "WHERE source = ? AND date = ? "
                "ORDER BY start",
                (source, r["date"]),
            ).fetchall()
            out.append(DaySummary(date=r["date"], **fields, workouts=[Workout(*w) for w in ws]))
        return out

    def table(self, name: str, start_ts: int, end_ts: int) -> list[dict[str, Any]]:
        """Raw rows of sleep_sessions / exercises / heart_rate_5min / spo2 in [start_ts, end_ts)."""
        col = {"sleep_sessions": "start", "exercises": "start", "heart_rate_5min": "ts", "spo2": "ts"}[name]
        cur = self._db.execute(
            f"SELECT * FROM {name} WHERE {col} >= ? AND {col} < ? ORDER BY {col}", (start_ts, end_ts)
        )
        keys = [d[0] for d in cur.description]
        return [dict(zip(keys, r, strict=True)) for r in cur.fetchall()]

    def hr_daily(self, start_ts: int, end_ts: int) -> dict[str, float]:
        """Average of the 5-min buckets per local day (any source)."""
        rows = self._db.execute(
            "SELECT date(ts, 'unixepoch', 'localtime') d, AVG(avg) FROM heart_rate_5min "
            "WHERE ts >= ? AND ts < ? GROUP BY d",
            (start_ts, end_ts),
        ).fetchall()
        return {d: v for d, v in rows}

    def prune(self, intraday_before: int, stages_before: int) -> dict[str, int]:
        """Drop 5-min HR and SpO2 rows older than `intraday_before` (epoch s) and the stage intervals of
        sleep sessions that ended before `stages_before`. Day summaries are kept."""
        out = {}
        for t in ("heart_rate_5min", "spo2"):
            out[t] = self._db.execute(f"DELETE FROM {t} WHERE ts < ?", (intraday_before,)).rowcount
        out["sleep_stages"] = self._db.execute(
            "UPDATE sleep_sessions SET stages = '[]' WHERE \"end\" < ? AND stages != '[]'", (stages_before,)
        ).rowcount
        self._db.commit()
        return out

    def first_date(self) -> str | None:
        row = self._db.execute("SELECT MIN(date) FROM days").fetchone()
        return row[0] if row else None


def _rank(source: str) -> int:
    return SOURCES.index(source) if source in SOURCES else len(SOURCES)


def epoch_range(start: date, end: date) -> tuple[int, int]:
    """[start 00:00, end+1 00:00) in local time as epoch seconds."""
    a = datetime.combine(start, datetime.min.time()).timestamp()
    b = datetime.combine(end + timedelta(days=1), datetime.min.time()).timestamp()
    return int(a), int(b)


class ArchivingProvider:
    """Wraps a provider (Zepp) so every fetched non-empty day lands in the archive too."""

    def __init__(self, inner: Any, archive: HealthArchive, source: str = "zepp") -> None:
        self.zepp = inner
        self.archive = archive
        self.source = source

    async def fetch(self, start: date, end: date) -> list[DaySummary]:
        days = await self.zepp.fetch(start, end)
        self.archive.upsert_days([d for d in days if not d.empty], self.source)
        return days
