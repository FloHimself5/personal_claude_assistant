"""Pure functions: today's notable day-context facts (sleep, heart rate, steps, calendar, time of day).

Each fact is emitted only when notable; the service decides whether (and which) to inject."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any

from ..health.models import DaySummary

SHORT_NIGHT_MIN = 6 * 60
SHORT_VS_AVG_MIN = 60
GOOD_NIGHT_MIN_HISTORY = 7
BUSY_EVENTS = 4
EARLY_START = (8, 30)
NEXT_EVENT_WINDOW = timedelta(hours=2)
RHR_DELTA = 6
RHR_MIN_POINTS = 4
LOW_STEPS = 3000
EVENING_HOUR = 19
DRY_RAIN_PCT = 40


@dataclass(frozen=True)
class Fact:
    key: str
    text: str
    topic: str
    """health | calendar | time — what a mute applies to."""
    ident: str = ""
    """Dedupe id (defaults to key); e.g. next_event uses the event so a new one counts as new."""

    @property
    def id(self) -> str:
        return self.ident or self.key

    def __str__(self) -> str:
        return f"{self.key} {self.text}"


def hm(minutes: float) -> str:
    m = round(minutes)
    return f"{m // 60}h{m % 60:02d}"


def _by_date(days: list[DaySummary]) -> dict[str, DaySummary]:
    return {d.date: d for d in days}


def _window(days: dict[str, DaySummary], today: date, start: int, end: int, attr: str) -> list[int]:
    """Values of `attr` for today-start .. today-end (inclusive, days back), skipping missing."""
    out = []
    for back in range(start, end + 1):
        d = days.get((today - timedelta(days=back)).isoformat())
        v = getattr(d, attr, None) if d else None
        if v:
            out.append(v)
    return out


def sleep_facts(days: list[DaySummary], today: date) -> list[Fact]:
    by = _by_date(days)
    night = by.get(today.isoformat())
    if night is None or not night.sleep_min:
        return []
    sleep = night.sleep_min
    prev = _window(by, today, 1, 14, "sleep_min")
    avg = sum(prev) / len(prev) if prev else None
    if sleep < SHORT_NIGHT_MIN or (avg is not None and avg - sleep > SHORT_VS_AVG_MIN):
        return [Fact("short_night", hm(sleep) + (f" (avg {hm(avg)})" if avg else ""), "health")]
    if len(prev) >= GOOD_NIGHT_MIN_HISTORY and sleep > max(prev) and sleep >= 7 * 60:
        return [Fact("good_night", f"{hm(sleep)}, best in 14d", "health")]
    return []


def rhr_fact(days: list[DaySummary], today: date) -> Fact | None:
    by = _by_date(days)
    recent = _window(by, today, 0, 6, "resting_hr")
    before = _window(by, today, 7, 13, "resting_hr")
    if len(recent) < RHR_MIN_POINTS or len(before) < RHR_MIN_POINTS:
        return None
    a, b = sum(recent) / len(recent), sum(before) / len(before)
    if a - b < RHR_DELTA:
        return None
    return Fact("rhr_up", f"7d avg {a:.0f} vs {b:.0f} bpm", "health")


def late_reply_fact(now: datetime) -> Fact | None:
    return Fact("late_reply", f"{now:%H:%M}", "time") if 1 <= now.hour < 5 else None


def _timed_today(events: list[Any], today: date) -> list[Any]:
    return sorted(
        (e for e in events if isinstance(e.start, datetime) and e.start.date() == today),
        key=lambda e: e.start,
    )


def busy_day_fact(events: list[Any], now: datetime, short_night: bool) -> Fact | None:
    timed = _timed_today(events, now.date())
    if not timed:
        return None
    first = timed[0].start
    early = (first.hour, first.minute) < EARLY_START
    if len(timed) >= BUSY_EVENTS or (short_night and early):
        return Fact("busy_day", f"{len(timed)} appts, first {first:%H:%M}", "calendar")
    return None


def next_event_fact(events: list[Any], now: datetime) -> Fact | None:
    for e in _timed_today(events, now.date()):
        start = e.start.astimezone(now.tzinfo) if now.tzinfo else e.start
        if now < start <= now + NEXT_EVENT_WINDOW:
            mins = int((start - now).total_seconds() // 60)
            # no square brackets: a title from an invitation must not close the `[context: …]` line
            title = (e.title or "event").strip()[:30].translate(str.maketrans("[]", "()"))
            text = f"{title} {start:%H:%M} (in {hm(mins)})"
            return Fact("next_event", text, "calendar", f"next_event:{e.id}")
    return None


def low_steps_fact(days: list[DaySummary], now: datetime, weather: dict[str, Any] | None) -> Fact | None:
    if now.hour < EVENING_HOUR:
        return None
    today = _by_date(days).get(now.date().isoformat())
    if today is None or today.steps is None or today.steps >= LOW_STEPS:
        return None
    dry = ""
    if weather is not None:
        rain = weather.get("rain_pct")
        if rain is not None and rain >= DRY_RAIN_PCT:
            return None
        dry = ", dry"
    return Fact("low_steps_evening", f"{today.steps:,} steps{dry}", "health")


def compute_facts(
    now: datetime,
    days: list[DaySummary] | None = None,
    events: list[Any] | None = None,
    weather: dict[str, Any] | None = None,
) -> list[Fact]:
    """All notable facts for `now` (local, aware or naive). None inputs = source unavailable."""
    out: list[Fact] = []
    if (f := late_reply_fact(now)) is not None:
        out.append(f)
    sleep: list[Fact] = sleep_facts(days, now.date()) if days else []
    out += sleep
    short = any(f.key == "short_night" for f in sleep)
    if events:
        busy, nxt = busy_day_fact(events, now, short), next_event_fact(events, now)
        if busy and nxt and nxt.ident == f"next_event:{_timed_today(events, now.date())[0].id}":
            nxt = None  # busy_day already names the first appointment's time
        out += [f for f in (busy, nxt) if f]
    if days:
        out += [f for f in (rhr_fact(days, now.date()), low_steps_fact(days, now, weather)) if f]
    return out
