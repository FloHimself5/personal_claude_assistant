"""Health data pushed by the companion app (Android Health Connect) via ``POST /api/v1/health``.

The app sends per-day summaries; they are stored as the same ``DaySummary`` the Zepp provider produces.
``AppHealthProvider`` serves them to ``HealthService``; ``AutoProvider`` prefers them while fresh."""

from __future__ import annotations

import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any

from .archive import HealthArchive, HrBucket, SleepSession, downsample_hr
from .models import DaySummary, Workout
from .store import HealthProvider, HealthStore

SOURCE = "app"
MAX_DAYS = 31
MAX_WORKOUTS = 30
MAX_SESSIONS = 100
MAX_STAGES = 300
MAX_HR_BUCKETS = 12_000
MAX_HR_SAMPLES = 20_000
MAX_SPO2 = 5_000
BODY_CAP = 1024 * 1024
FRESH_HOURS = 36.0
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class PayloadError(ValueError):
    pass


def _num(d: dict[str, Any], key: str, lo: float, hi: float) -> float | None:
    v = d.get(key)
    if v is None:
        return None
    if isinstance(v, bool) or not isinstance(v, int | float) or not lo <= v <= hi:
        raise PayloadError(f"{key} must be a number in {lo:g}..{hi:g}")
    return float(v)


def _int(d: dict[str, Any], key: str, lo: float, hi: float) -> int | None:
    v = _num(d, key, lo, hi)
    return None if v is None else round(v)


def _obj(v: Any, what: str) -> dict[str, Any]:
    if v is None:
        return {}
    if not isinstance(v, dict):
        raise PayloadError(f"{what} must be an object")
    return v


TS_MAX = 4_102_444_800  # 2100-01-01


def parse_day(raw: Any) -> DaySummary:
    """One day of the app payload → DaySummary. Sleep belongs to the day the night ended (as with Zepp)."""
    d = _obj(raw, "day")
    day = d.get("date")
    if not isinstance(day, str) or not _DATE.match(day):
        raise PayloadError("date must be YYYY-MM-DD")
    try:
        date.fromisoformat(day)
    except ValueError:
        raise PayloadError("date must be YYYY-MM-DD") from None
    sleep = _obj(d.get("sleep"), "sleep")
    workouts = []
    exercises = d.get("exercises") or []
    if not isinstance(exercises, list) or len(exercises) > MAX_WORKOUTS:
        raise PayloadError(f"exercises must be a list (max {MAX_WORKOUTS})")
    for e in exercises:
        e = _obj(e, "exercise")
        start = _int(e, "start", 0, TS_MAX)
        if start is None:
            raise PayloadError("exercise start required")
        minutes = _int(e, "minutes", 0, 24 * 60)
        end = _int(e, "end", 0, TS_MAX)
        if minutes is None:
            minutes = max(0, round(((end or start) - start) / 60))
        kind = e.get("type")
        workouts.append(
            Workout(
                start_ts=start,
                kind=kind[:40] if isinstance(kind, str) and kind else "exercise",
                minutes=minutes,
                distance_m=_int(e, "distance_m", 0, 1_000_000),
                kcal=_int(e, "kcal", 0, 20_000),
                avg_hr=_int(e, "avg_hr", 20, 250),
            )
        )
    spo2 = _num(d, "spo2_avg", 50, 100)
    return DaySummary(
        date=day,
        steps=_int(d, "steps", 0, 200_000),
        distance_m=_int(d, "distance_m", 0, 1_000_000),
        kcal=_int(d, "active_kcal", 0, 20_000),
        sleep_min=_int(sleep, "total_min", 0, 24 * 60),
        deep_min=_int(sleep, "deep_min", 0, 24 * 60),
        light_min=_int(sleep, "light_min", 0, 24 * 60),
        rem_min=_int(sleep, "rem_min", 0, 24 * 60),
        awake_min=_int(sleep, "awake_min", 0, 24 * 60),
        bed_ts=_int(sleep, "start", 0, TS_MAX),
        wake_ts=_int(sleep, "end", 0, TS_MAX),
        resting_hr=_int(d, "resting_hr", 20, 250),
        avg_hr=_int(d, "avg_hr", 20, 250),
        max_hr=_int(d, "max_hr", 20, 250),
        spo2=None if spo2 is None else round(spo2),
        weight_kg=_num(d, "weight_kg", 1, 500),
        workouts=sorted(workouts, key=lambda w: w.start_ts),
    )


@dataclass
class Upload:
    days: list[DaySummary] = field(default_factory=list)
    sleep: list[SleepSession] = field(default_factory=list)
    hr: list[HrBucket] = field(default_factory=list)
    spo2: list[tuple[int, float]] = field(default_factory=list)


def _list(body: dict[str, Any], key: str, cap: int) -> list[Any]:
    v = body.get(key) or []
    if not isinstance(v, list) or len(v) > cap:
        raise PayloadError(f"{key} must be a list (max {cap})")
    return v


def _ts(d: dict[str, Any], key: str) -> int:
    v = _int(d, key, 0, TS_MAX)
    if v is None:
        raise PayloadError(f"{key} required")
    return v


def parse_upload(body: Any) -> Upload:
    """``POST /api/v1/health`` body → Upload. Raises PayloadError (→ 400)."""
    body = _obj(body, "body")
    up = Upload(days=[parse_day(x) for x in _list(body, "days", MAX_DAYS)])
    for raw in _list(body, "sleep_sessions", MAX_SESSIONS):
        s = _obj(raw, "sleep session")
        stages = []
        for st in _list(s, "stages", MAX_STAGES):
            st = _obj(st, "stage")
            kind = st.get("stage")
            stages.append({"start": _ts(st, "start"), "end": _ts(st, "end"),
                           "stage": kind[:20] if isinstance(kind, str) else "unknown"})  # fmt: skip
        day = s.get("date")
        up.sleep.append(SleepSession(_ts(s, "start"), _ts(s, "end"), stages,
                                     day if isinstance(day, str) and _DATE.match(day) else None))  # fmt: skip
    for raw in _list(body, "heart_rate_5min", MAX_HR_BUCKETS):
        b = _obj(raw, "heart rate bucket")
        avg = _num(b, "avg", 20, 250)
        lo, hi = _int(b, "min", 20, 250), _int(b, "max", 20, 250)
        if avg is None:
            raise PayloadError("avg required")
        ts = _ts(b, "ts") // 300 * 300
        up.hr.append(HrBucket(ts, round(avg, 1), lo if lo is not None else round(avg),
                              hi if hi is not None else round(avg), _int(b, "n", 0, 100_000)))  # fmt: skip
    samples = [_obj(x, "heart rate sample") for x in _list(body, "heart_rate", MAX_HR_SAMPLES)]
    raw_hr = [(_ts(o, "ts"), _num(o, "bpm", 20, 250) or 0.0) for o in samples]
    up.hr += downsample_hr(raw_hr)
    for raw in _list(body, "spo2", MAX_SPO2):
        o = _obj(raw, "spo2 sample")
        v = _num(o, "value", 50, 100)
        if v is None:
            raise PayloadError("spo2 value required")
        up.spo2.append((_ts(o, "ts"), v))
    if not (up.days or up.sleep or up.hr or up.spo2):
        raise PayloadError("nothing to store (days, sleep_sessions, heart_rate_5min, heart_rate, spo2)")
    return up


def parse_days(body: Any) -> list[DaySummary]:
    return parse_upload(body).days


class HealthIngest:
    """Stores an upload in the archive (idempotent upserts) and drops the summary cache for its days."""

    def __init__(self, archive: HealthArchive, cache: HealthStore | None = None) -> None:
        self.archive = archive
        self.cache = cache

    def ingest(self, up: Upload) -> dict[str, int]:
        counts = {
            "days": self.archive.upsert_days(up.days, SOURCE),
            "sleep_sessions": self.archive.upsert_sleep(up.sleep, SOURCE),
            "heart_rate_5min": self.archive.upsert_hr(up.hr, SOURCE),
            "spo2": self.archive.upsert_spo2(up.spo2, SOURCE),
        }
        if self.cache is not None and up.days:
            self.cache.invalidate([d.date for d in up.days])
        return counts

    def summary(self) -> dict[str, Any]:
        from .query import summary

        return summary(self.archive)


class AppHealthProvider:
    """``health.provider: app``: only what the companion app pushed."""

    def __init__(self, archive: HealthArchive) -> None:
        self.archive = archive

    async def fetch(self, start: date, end: date) -> list[DaySummary]:
        return self.archive.summaries(start.isoformat(), end.isoformat(), SOURCE)


class AutoProvider:
    """``health.provider: auto``: app data while the last push is < `fresh_hours` old (Zepp fills days the
    app lacks); otherwise Zepp (app days fill gaps). Without Zepp credentials it is app-only."""

    def __init__(
        self,
        archive: HealthArchive,
        zepp: HealthProvider | None,
        *,
        fresh_hours: float = FRESH_HOURS,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.archive = archive
        self.zepp = zepp
        self.fresh_s = fresh_hours * 3600
        self.clock = clock

    def app_fresh(self) -> bool:
        at = self.archive.last_update(SOURCE)
        return at is not None and self.clock() - at < self.fresh_s

    async def fetch(self, start: date, end: date) -> list[DaySummary]:
        app = {d.date: d for d in self.archive.summaries(start.isoformat(), end.isoformat(), SOURCE)}
        if self.zepp is None:
            return list(app.values())
        if self.app_fresh():
            n = (end - start).days + 1
            missing = [d for i in range(n) if (d := (start + timedelta(days=i)).isoformat()) not in app]
            if not missing:
                return list(app.values())
            zepp = {x.date: x for x in await self.zepp.fetch(date.fromisoformat(missing[0]), end)}
            return list({**{d: zepp[d] for d in missing if d in zepp}, **app}.values())
        zepp = {x.date: x for x in await self.zepp.fetch(start, end) if not x.empty}
        return list({**app, **zepp}.values())
