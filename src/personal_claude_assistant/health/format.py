"""Text for briefings and the health tool (final lines, shown verbatim)."""

from __future__ import annotations

from datetime import date, datetime, timedelta, tzinfo
from statistics import mean

from .models import DaySummary


def dur(m: int) -> str:
    """7 h 12 min · 45 min."""
    h, mm = divmod(int(m), 60)
    return f"{h} h {mm:02d} min" if h else f"{mm} min"


def short(m: int) -> str:
    """1 h 40 · 45 min."""
    h, mm = divmod(int(m), 60)
    return f"{h} h {mm:02d}" if h else f"{mm} min"


def clock(ts: int, tz: tzinfo | None) -> str:
    return datetime.fromtimestamp(ts, tz).strftime("%H:%M")


def sleep_line(d: DaySummary, tz: tzinfo | None = None) -> str | None:
    if not d.sleep_min:
        return f"❤️ RHR {d.resting_hr}" if d.resting_hr else None
    parts = [f"deep {short(d.deep_min)}" if d.deep_min else None]
    parts.append(f"REM {short(d.rem_min)}" if d.rem_min else None)
    detail = ", ".join(p for p in parts if p)
    line = f"😴 {dur(d.sleep_min)}" + (f" ({detail})" if detail else "")
    if d.bed_ts and d.wake_ts:
        line += f" · {clock(d.bed_ts, tz)}–{clock(d.wake_ts, tz)}"
    if d.resting_hr:
        line += f" · RHR {d.resting_hr}"
    return line


def activity_line(d: DaySummary) -> str | None:
    if not d.steps:
        return None
    line = f"👣 {d.steps:,} steps"
    if d.distance_m:
        line += f" · {d.distance_m / 1000:.1f} km"
    if d.kcal:
        line += f" · {d.kcal} kcal"
    return line


def workout_line(d: DaySummary) -> str | None:
    if not d.workouts:
        return None
    items = []
    for w in d.workouts:
        s = f"{w.kind} {dur(w.minutes)}"
        if w.distance_m:
            s += f" {w.distance_m / 1000:.1f} km"
        if w.avg_hr:
            s += f" Ø{w.avg_hr} bpm"
        items.append(s)
    return "🏃 " + " · ".join(items)


def vitals_line(d: DaySummary) -> str | None:
    parts = []
    if d.pai is not None:
        parts.append(f"PAI {d.pai}")
    if d.stress_avg is not None:
        parts.append(f"stress {d.stress_avg}")
    if d.spo2 is not None:
        parts.append(f"SpO2 {d.spo2}%")
    return " · ".join(parts) or None


def _by_date(days: list[DaySummary]) -> dict[str, DaySummary]:
    return {d.date: d for d in days}


def briefing_lines(days: list[DaySummary], today: date, tz: tzinfo | None = None) -> list[str]:
    """Last night's sleep (stored on the day it ended) + resting HR."""
    d = _by_date(days).get(today.isoformat())
    line = sleep_line(d, tz) if d else None
    return [line] if line else []


def evening_lines(days: list[DaySummary], today: date) -> list[str]:
    d = _by_date(days).get(today.isoformat())
    if d is None:
        return []
    return [x for x in (activity_line(d), workout_line(d), vitals_line(d)) if x]


def _avg(days: list[DaySummary], attr: str) -> float | None:
    vals = [v for d in days if (v := getattr(d, attr))]
    return mean(vals) if vals else None


def _delta(cur: float, prev: float | None, unit: str = "", pct: bool = False) -> str:
    if prev is None or not prev:
        return ""
    diff = (cur - prev) / prev * 100 if pct else cur - prev
    sign = "+" if diff >= 0 else "−"
    if pct:
        return f" ({sign}{abs(diff):.0f}% vs prev. week)"
    if unit == "min":
        return f" ({sign}{dur(abs(round(diff)))} vs prev. week)"
    return f" ({sign}{abs(round(diff))} vs prev. week)"


def weekly_lines(days: list[DaySummary], today: date) -> list[str]:
    """7-day averages (ending today) vs the 7 days before."""
    cut = (today - timedelta(days=6)).isoformat()
    cur = [d for d in days if d.date >= cut]
    prev = [d for d in days if d.date < cut]
    out = []
    if (s := _avg(cur, "sleep_min")) is not None:
        out.append(f"😴 Ø {dur(round(s))}/night{_delta(s, _avg(prev, 'sleep_min'), 'min')}")
    if (st := _avg(cur, "steps")) is not None:
        out.append(f"👣 Ø {round(st):,} steps/day{_delta(st, _avg(prev, 'steps'), pct=True)}")
    if (r := _avg(cur, "resting_hr")) is not None:
        out.append(f"❤️ RHR Ø {round(r)}{_delta(r, _avg(prev, 'resting_hr'))}")
    n = sum(len(d.workouts) for d in cur)
    if n:
        mins = sum(w.minutes for d in cur for w in d.workouts)
        out.append(f"🏃 {n} workout{'s' if n > 1 else ''}, {dur(mins)}")
    return out


def compact(days: list[DaySummary], tz: tzinfo | None = None) -> str:
    """One line per day for the model; averages when several days."""
    if not days:
        return "No health data for that period."
    lines = []
    for d in days:
        parts = []
        if d.sleep_min:
            s = f"sleep {short(d.sleep_min)}"
            st = [
                f"{k} {short(v)}"
                for k, v in (("deep", d.deep_min), ("light", d.light_min), ("REM", d.rem_min))
                if v
            ]
            if d.awake_min:
                st.append(f"awake {d.awake_min}m")
            s += f" ({', '.join(st)})" if st else ""
            if d.bed_ts and d.wake_ts:
                s += f" {clock(d.bed_ts, tz)}-{clock(d.wake_ts, tz)}"
            parts.append(s)
        if d.resting_hr:
            parts.append(f"RHR {d.resting_hr}")
        if d.steps:
            act = f"{d.steps} steps"
            act += f" {d.distance_m / 1000:.1f}km" if d.distance_m else ""
            act += f" {d.kcal}kcal" if d.kcal else ""
            parts.append(act)
        if w := workout_line(d):
            parts.append(w.removeprefix("🏃 "))
        if v := vitals_line(d):
            parts.append(v)
        lines.append(f"{d.date}: " + " | ".join(parts))
    if len(days) > 2:
        avg = []
        if (s := _avg(days, "sleep_min")) is not None:
            avg.append(f"sleep {short(round(s))}")
        if (st := _avg(days, "steps")) is not None:
            avg.append(f"{round(st)} steps")
        if (r := _avg(days, "resting_hr")) is not None:
            avg.append(f"RHR {round(r)}")
        if avg:
            lines.append("avg: " + " | ".join(avg))
    return "\n".join(lines)
