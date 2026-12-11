"""Briefing editions (B50-B52): the Monday week shape, the travel-day mode and the evening shutdown.

Pure functions over typed facts (events as in routines/brief_rules.py); the service gathers the data."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from .brief_rules import hm, mins, timed

DAY = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
EVENING_FROM = 18 * 60
BUSY_MIN = 300
"""Timed minutes from which a day counts as busy."""
HIDDEN_IN_TRAVEL = ("todos", "markets", "football", "for_you", "usage", "selfcheck")
"""Sections that stay out of the travel-day brief (the kitchen line is dropped from "today" too)."""


# --- B51: Monday edition -------------------------------------------------------------------------


def load(events: list[dict[str, Any]]) -> str:
    """busy / light / free by the timed minutes of a day (all-day entries do not count)."""
    total = sum(mins(e["end"]) - mins(e["start"]) for e in timed(events))
    return "busy" if total >= BUSY_MIN else "light" if total else "free"


def evening_free(events: list[dict[str, Any]]) -> bool:
    return all(mins(e["end"]) <= EVENING_FROM for e in timed(events))


def week_shape(
    days: dict[date, list[dict[str, Any]]], partner: dict[date, list[dict[str, Any]]] | None = None
) -> list[str]:
    """``Mon busy · Tue light …``, the free evenings and (with the partner's busy times) the shared ones."""
    ordered = sorted(days)
    strip = " · ".join(f"{DAY[d.weekday()]} {load(days[d])}" for d in ordered if d.weekday() < 5 or days[d])
    free = [d for d in ordered if evening_free(days[d])]
    out = [strip, "Free evenings: " + (", ".join(DAY[d.weekday()] for d in free) or "none")]
    if partner is not None:
        both = [d for d in free if evening_free(partner.get(d, []))]
        out.append("Both free: " + (", ".join(DAY[d.weekday()] for d in both) or "none"))
    return out


def goal_choices(todos: list[str], limit: int = 5) -> list[str]:
    seen: list[str] = []
    for t in todos:
        if t and t not in seen:
            seen.append(t)
    return seen[:limit]


# --- B52: travel day -----------------------------------------------------------------------------


def travel_mode(
    events: list[dict[str, Any]],
    groups: list[dict[str, Any]],
    countdowns: list[dict[str, Any]],
    today: date,
) -> dict[str, str] | None:
    """{reason, title, destination} when today is a travel day: a travel event in the calendar, an
    expense group of kind "trip" that spans today, or a `us` date of kind trip that is today."""
    for e in events:
        if e.get("kind") == "travel":
            return {"reason": "calendar", "title": e["title"], "destination": e.get("location") or ""}
    iso = today.isoformat()
    for g in groups:
        if (
            g.get("kind") == "trip"
            and g.get("start")
            and g["start"] <= iso
            and (not g.get("end") or iso <= g["end"])
        ):
            return {"reason": "expenses", "title": g.get("name", "trip"), "destination": g.get("name", "")}
    for c in countdowns:
        if c.get("kind") == "trip" and c.get("days") == 0:
            return {"reason": "us", "title": c["title"], "destination": c["title"]}
    return None


def travel_lines(events: list[dict[str, Any]], leave: dict[str, Any] | None, commute: list[str]) -> list[str]:
    """The timetable: the day's timed entries, the leave-by and the transit / driving lines."""
    out = [f"{e['start']}–{e['end']} {e['title']}" for e in timed(events)]
    if leave and leave.get("time"):
        out.insert(0, f"Leave by {leave['time']} ({leave.get('via', 'route')})")
    return out + [str(x) for x in commute]


# --- B50: evening shutdown ---------------------------------------------------------------------


def alarm_time(first_start: str | None, lead_min: int, default: str = "07:00") -> str:
    """The suggested wake time for tomorrow: `lead_min` before the first appointment (never before
    05:30, rounded down to 5 minutes), `default` on a free day."""
    if not first_start:
        return default
    at = max(mins(first_start) - lead_min, 5 * 60 + 30)
    return hm(at - at % 5)


def one_thing_choices(todos: list[str], events: list[dict[str, Any]], limit: int = 4) -> list[str]:
    """Candidates for tomorrow's one thing: open todos first, then the first non-routine appointments."""
    out = goal_choices(todos, limit)
    for e in timed(events):
        if len(out) >= limit:
            break
        if e.get("kind") != "other" or e.get("location"):
            out.append(f"{e['title']} {e['start']}")
    return out[:limit]


def tomorrow(d: date) -> date:
    return d + timedelta(days=1)
