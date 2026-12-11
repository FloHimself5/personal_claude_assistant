"""Trends over the long-term archive: ``health_query`` (Jarvis tool), dashboard page, export CLI."""

from __future__ import annotations

import csv
import io
import json
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

from .archive import DAY_COLS, HealthArchive, epoch_range

METRICS: dict[str, tuple[str, str]] = {
    # name: (day column, unit) — unit "min" is shown as h:mm
    "sleep": ("sleep_min", "min"),
    "deep_sleep": ("deep_min", "min"),
    "rem_sleep": ("rem_min", "min"),
    "light_sleep": ("light_min", "min"),
    "awake": ("awake_min", "min"),
    "resting_hr": ("resting_hr", "bpm"),
    "avg_hr": ("avg_hr", "bpm"),
    "max_hr": ("max_hr", "bpm"),
    "steps": ("steps", "steps"),
    "active_kcal": ("active_kcal", "kcal"),
    "spo2": ("spo2_avg", "%"),
    "weight": ("weight_kg", "kg"),
    "exercise_minutes": ("exercise_min", "min"),
}
AGGS = ("day", "week", "month")
SUMMED = {"steps", "exercise_minutes", "active_kcal"}
"""Also report a period total for these."""


@dataclass
class Period:
    key: str
    """2026-12-09 | 2026-W49 | 2026-12"""
    avg: float
    min: float
    max: float
    total: float
    n: int


def period_key(d: date, agg: str) -> str:
    if agg == "week":
        y, w, _ = d.isocalendar()
        return f"{y}-W{w:02d}"
    if agg == "month":
        return f"{d.year}-{d.month:02d}"
    return d.isoformat()


def daily_values(archive: HealthArchive, metric: str, start: date, end: date) -> dict[str, float]:
    """date -> value (app preferred over zepp); days without a value are left out."""
    col, _ = METRICS[metric]
    out = {}
    for r in archive.day_rows(start.isoformat(), end.isoformat()):
        v = r.get(col)
        if v is not None:
            out[r["date"]] = float(v)
    return out


def aggregate(values: dict[str, float], agg: str) -> list[Period]:
    groups: dict[str, list[float]] = {}
    for d in sorted(values):
        groups.setdefault(period_key(date.fromisoformat(d), agg), []).append(values[d])
    return [Period(k, sum(v) / len(v), min(v), max(v), sum(v), len(v)) for k, v in groups.items()]


def fmt(v: float, unit: str) -> str:
    if unit == "min":
        m = round(v)
        return f"{m // 60}h{m % 60:02d}"
    if unit in ("kg", "%"):
        return f"{v:.1f}{unit if unit == '%' else ' kg'}"
    if unit == "steps":
        return f"{round(v):,}".replace(",", " ")
    return f"{round(v)} {unit}"


def parse_date(s: str | None, default: date) -> date:
    if not s:
        return default
    return date.fromisoformat(str(s)[:10])


def query_text(archive: HealthArchive, metric: str, start: date, end: date, agg: str = "week") -> str:
    """Compact text table for the model, e.g. "sleep per week (avg, min–max, days): …"."""
    if metric not in METRICS:
        return f"Unknown metric {metric!r}. Known: {', '.join(METRICS)}."
    if agg not in AGGS:
        return f"agg must be one of {', '.join(AGGS)}."
    if end < start:
        start, end = end, start
    _, unit = METRICS[metric]
    periods = aggregate(daily_values(archive, metric, start, end), agg)
    if not periods:
        first = archive.first_date()
        hint = f" Data starts {first}." if first else " The archive is empty."
        return f"No {metric} data between {start} and {end}.{hint}"
    head = (
        f"{metric} per {agg}, {start}..{end} (avg, min–max, days"
        + (", total" if metric in SUMMED else "")
        + "):"
    )
    lines = [head]
    for p in periods:
        line = f"{p.key}: {fmt(p.avg, unit)} ({fmt(p.min, unit)}–{fmt(p.max, unit)}, {p.n}d"
        if metric in SUMMED:
            line += f", total {fmt(p.total, unit)}"
        lines.append(line + ")")
    if len(periods) > 1:
        a, b = periods[0].avg, periods[-1].avg
        diff = b - a
        sign = "+" if diff >= 0 else "−"
        lines.append(
            f"change first→last {agg}: {sign}{fmt(abs(diff), unit)}" + (f" ({diff / a:+.0%})" if a else "")
        )
    return "\n".join(lines)


# ---- export --------------------------------------------------------------------------------------

CSV_COLS = ("date", "source", *DAY_COLS, "exercise_min", "updated_at")


def export_csv(archive: HealthArchive, start: date, end: date) -> str:
    """One row per day and source (all sources kept)."""
    buf = io.StringIO()
    w = csv.DictWriter(buf, CSV_COLS, extrasaction="ignore", lineterminator="\n")
    w.writeheader()
    for src in ("app", "zepp"):
        for r in archive.day_rows(start.isoformat(), end.isoformat(), src):
            w.writerow(r)
    return buf.getvalue()


def export_json(archive: HealthArchive, start: date, end: date) -> str:
    a, b = epoch_range(start, end)
    data: dict[str, Any] = {
        "from": start.isoformat(),
        "to": end.isoformat(),
        "days": [r for s in ("app", "zepp") for r in archive.day_rows(start.isoformat(), end.isoformat(), s)],
    }
    for t in ("sleep_sessions", "exercises", "heart_rate_5min", "spo2"):
        rows = archive.table(t, a, b)
        for r in rows:
            if isinstance(r.get("stages"), str):
                r["stages"] = json.loads(r["stages"])
        data[t] = rows
    return json.dumps(data, indent=1)


def trend_series(archive: HealthArchive, start: date, end: date) -> dict[str, dict[str, float]]:
    """Daily sleep (h), resting HR, steps for the dashboard page."""
    sleep = {d: v / 60 for d, v in daily_values(archive, "sleep", start, end).items()}
    return {
        "sleep": sleep,
        "resting_hr": daily_values(archive, "resting_hr", start, end),
        "steps": daily_values(archive, "steps", start, end),
    }


def day_list(start: date, end: date) -> list[str]:
    return [(start + timedelta(days=i)).isoformat() for i in range((end - start).days + 1)]


def _avg(vals: list[float]) -> float | None:
    return round(sum(vals) / len(vals), 1) if vals else None


def summary(archive: HealthArchive | None, today: date | None = None) -> dict[str, Any]:
    """Compact dashboard numbers for ``GET /health/summary``; anything without data is ``None``."""
    today = today or date.today()
    out: dict[str, Any] = {
        "date": today.isoformat(),
        "sleep": None,
        "steps": None,
        "resting_hr": None,
        "weight": None,
    }
    if archive is None:
        return out
    try:
        rows = archive.day_rows((today - timedelta(days=30)).isoformat(), today.isoformat())
    except Exception:  # noqa: BLE001 - a broken archive must not break the page
        return out
    by = {r["date"]: r for r in rows}

    def series(col: str, days: int) -> list[tuple[str, float]]:
        lo = (today - timedelta(days=days - 1)).isoformat()
        return [(d, float(by[d][col])) for d in sorted(by) if d >= lo and by[d].get(col) is not None]

    sleep = [(d, v) for d, v in series("sleep_min", 7) if v > 0]
    if sleep:
        out["sleep"] = {
            "as_of": sleep[-1][0],
            "last_min": round(sleep[-1][1]),
            "avg7_min": round(_avg([v for _, v in sleep]) or 0),
        }
    st = [(d, v) for d, v in series("steps", 30) if v > 0]
    if st:
        lo7 = (today - timedelta(days=6)).isoformat()
        out["steps"] = {
            "as_of": st[-1][0],
            "today": round(st[-1][1]) if st[-1][0] == today.isoformat() else None,
            "latest": round(st[-1][1]),
            "avg7": round(_avg([v for d, v in st if d >= lo7]) or 0),
            "avg30": round(_avg([v for _, v in st]) or 0),
        }
    hr = series("resting_hr", 7)
    if hr:
        out["resting_hr"] = {
            "as_of": hr[-1][0],
            "latest": round(hr[-1][1]),
            "avg7": _avg([v for _, v in hr]),
            "trend7": [round(v) for _, v in hr],
        }
    wt = series("weight_kg", 30)
    if wt:
        d, latest = wt[-1]

        def change(days: int) -> float | None:
            lo = (date.fromisoformat(d) - timedelta(days=days)).isoformat()
            older = [v for dd, v in wt if lo <= dd < d]
            return round(latest - older[0], 1) if older else None

        out["weight"] = {
            "as_of": d,
            "latest_kg": round(latest, 1),
            "change7_kg": change(7),
            "change30_kg": change(30),
        }
    return out
