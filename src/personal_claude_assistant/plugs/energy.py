"""Energy insights from plugs.db: kWh per plug per day / week (integrated power) and standby power."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta, tzinfo
from typing import Any

from .readings import ReadingsStore

MAX_GAP_S = 300.0  # a longer hole between two readings (plug offline, restart) is not integrated
STANDBY_MAX_W = 20.0  # relay on but below this = standing by; above = in use
STANDBY_WINDOW = 5  # a power level only counts as standby when it held for this many readings in a row


def _parse(ts: str) -> datetime:
    d = datetime.fromisoformat(ts)
    return d if d.tzinfo else d.replace(tzinfo=UTC)


def integrate(rows: list[dict[str, Any]], tz: tzinfo | None = None) -> dict[date, float]:
    """Wh per local day. Rows must be sorted oldest first; trapezoid rule, gaps over MAX_GAP_S skipped."""
    out: dict[date, float] = {}
    prev: tuple[datetime, float] | None = None
    for r in rows:
        if not r["reachable"] or r["power_w"] is None:
            prev = None
            continue
        t, p = _parse(r["ts"]), float(r["power_w"])
        if r["is_on"] is False:
            p = 0.0
        if prev is not None:
            dt = (t - prev[0]).total_seconds()
            if 0 < dt <= MAX_GAP_S:
                day = prev[0].astimezone(tz).date()
                out[day] = out.get(day, 0.0) + (prev[1] + p) / 2 * dt / 3600
        prev = (t, p)
    return out


def standby_w(rows: list[dict[str, Any]]) -> float | None:
    """Lowest sustained power (W) while the relay is on and the load is small; None when never seen."""
    best: float | None = None
    run: list[float] = []
    for r in rows:
        if not r["reachable"] or r["power_w"] is None or r["is_on"] is not True:
            run = []
            continue
        run.append(float(r["power_w"]))
        if len(run) >= STANDBY_WINDOW:
            level = max(run[-STANDBY_WINDOW:])
            if level <= STANDBY_MAX_W and (best is None or level < best):
                best = level
    return best


def energy_report(
    store: ReadingsStore, plug: str = "", days: int = 7, tz: tzinfo | None = None, now: datetime | None = None
) -> dict[str, Any]:
    """{plug: {days: [{date, kwh}], weeks: [{week_start, kwh}], total_kwh, standby_w}} for the last `days`
    local days (today included); weeks start on Monday."""
    now = (now or datetime.now(UTC)).astimezone(tz)
    first = now.date() - timedelta(days=max(1, days) - 1)
    since = datetime.combine(first, datetime.min.time(), tzinfo=now.tzinfo).astimezone(UTC)
    out: dict[str, Any] = {}
    for name in [plug] if plug else store.plugs():
        rows = store.query(name, since=since.isoformat(timespec="seconds"), limit=10**7, newest_first=False)
        per_day = integrate(rows, now.tzinfo)
        day_list = [first + timedelta(days=i) for i in range((now.date() - first).days + 1)]
        weeks: dict[date, float] = {}
        for d in day_list:
            monday = d - timedelta(days=d.weekday())
            weeks[monday] = weeks.get(monday, 0.0) + per_day.get(d, 0.0)
        out[name] = {
            "days": [{"date": d.isoformat(), "kwh": round(per_day.get(d, 0.0) / 1000, 4)} for d in day_list],
            "weeks": [
                {"week_start": d.isoformat(), "kwh": round(w / 1000, 4)} for d, w in sorted(weeks.items())
            ],
            "total_kwh": round(sum(per_day.get(d, 0.0) for d in day_list) / 1000, 4),
            "standby_w": standby_w(rows),
        }
    return out


def energy_text(report: dict[str, Any]) -> str:
    lines = []
    for name, r in report.items():
        sb = r["standby_w"]
        stand = f", standby {sb:.1f} W" if sb is not None else ""
        days = " ".join(f"{d['date'][5:]} {d['kwh']:.2f}" for d in r["days"])
        lines.append(f"{name}: {r['total_kwh']:.3f} kWh in {len(r['days'])} d{stand}\n  kWh/day: {days}")
    return "\n".join(lines) or "no readings yet"


def weekly_line(report: dict[str, Any]) -> str:
    """One line for the weekly review; "" when there is nothing to say."""
    parts = [f"{n} {r['total_kwh']:.1f} kWh" for n, r in report.items() if r["total_kwh"] > 0]
    if not parts:
        return ""
    sb = [
        (n, r["standby_w"]) for n, r in report.items() if r["standby_w"] is not None and r["standby_w"] >= 1
    ]
    stand = "; standby: " + ", ".join(f"{n} {w:.0f} W" for n, w in sb) if sb else ""
    return "Plugs, last 7 days: " + ", ".join(parts) + stand
