"""Local rules of the brief2 briefing (no model, no network): day shape, free slot, clothing hint,
"the one thing", closing line, section scoring and the line budget.

Events are dicts: ``{"id", "cal_id", "title", "start": "HH:MM"|None, "end": "HH:MM"|None, "all_day",
"location", "kind"}`` (`routines.collectors.events`)."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any

# --- time helpers ----------------------------------------------------------------------------


def mins(hhmm: str) -> int:
    h, m = hhmm.split(":")
    return int(h) * 60 + int(m)


def hm(minutes: int) -> str:
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def timed(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out = [e for e in events if not e.get("all_day") and e.get("start") and e.get("end")]
    return sorted(out, key=lambda e: mins(e["start"]))


MEDICAL = ("arzt", "doctor", "dentist", "zahn", "clinic", "praxis", "physio", "therapy", "hospital")
TRAVEL = ("flight", "flug", "train", "zug", "airport", "bahn", "trip", "reise")
SOCIAL = ("dinner", "lunch", "birthday", "party", "drinks", "coffee", "essen", "geburtstag")
WORK = ("meeting", "standup", "sync", "review", "call", "interview", "workshop", "1:1")


def classify(title: str) -> str:
    t = title.lower()
    for kind, words in (("medical", MEDICAL), ("travel", TRAVEL), ("work", WORK), ("social", SOCIAL)):
        if any(w in t for w in words):
            return kind
    return "other"


# --- B20: day shape + first leave-by -------------------------------------------------------------


def day_shape(events: list[dict[str, Any]]) -> str:
    """``busy morning · free from 15:00`` (``open day`` without timed appointments)."""
    ev = timed(events)
    if not ev:
        return "open day"
    busy = [0, 0, 0]  # morning < 12:00, afternoon < 17:00, evening
    for e in ev:
        s, t = mins(e["start"]), mins(e["end"])
        for i, (lo, hi) in enumerate(((0, 720), (720, 1020), (1020, 1440))):
            busy[i] += max(0, min(t, hi) - max(s, lo))
    names = ["morning", "afternoon", "evening"]
    heavy = [n for n, b in zip(names, busy, strict=True) if b >= 120]
    parts = []
    if len(heavy) >= 2:
        parts.append(
            "busy day" if "morning" in heavy and "afternoon" in heavy else f"busy {heavy[0]} and {heavy[1]}"
        )
    elif heavy:
        parts.append(f"busy {heavy[0]}")
    else:
        parts.append(f"{len(ev)} appointment{'s' if len(ev) != 1 else ''}")
    last = max(mins(e["end"]) for e in ev)
    if last <= 17 * 60:
        parts.append(f"free from {hm(last)}")
    elif mins(ev[0]["start"]) >= 12 * 60:
        parts.append(f"free until {ev[0]['start']}")
    return " · ".join(parts)


def leave_text(leave: dict[str, Any] | None) -> str:
    """``leave by 08:20 (train)`` from the merged transit/commute fact."""
    if not leave or not leave.get("time"):
        return ""
    via = f" ({leave['via']})" if leave.get("via") else ""
    return f"leave by {leave['time']}{via}"


def shape_line(events: list[dict[str, Any]], leave: dict[str, Any] | None) -> str:
    return " · ".join(x for x in (day_shape(events), leave_text(leave)) if x)


# --- B21: best free slot + the one thing ---------------------------------------------------------


def free_slots(
    events: list[dict[str, Any]], start: str, end: str, now_min: int = 0, minimum: int = 30
) -> list[tuple[int, int]]:
    """Free gaps (minutes since midnight) between `start` and `end`, not before `now_min`."""
    lo, hi = max(mins(start), now_min), mins(end)
    cur, out = lo, []
    for e in timed(events):
        s, t = mins(e["start"]), mins(e["end"])
        if s - cur >= minimum:
            out.append((cur, min(s, hi)))
        cur = max(cur, t)
    if hi - cur >= minimum:
        out.append((cur, hi))
    return [(a, b) for a, b in out if b - a >= minimum and a < hi]


def best_slot(
    events: list[dict[str, Any]], start: str, end: str, now_min: int, length: int
) -> tuple[int, int] | None:
    """Earliest gap that holds `length` minutes (preferring one with 30 min to spare), as (from, to)."""
    gaps = free_slots(events, start, end, now_min, length)
    if not gaps:
        return None
    roomy = [g for g in gaps if g[1] - g[0] >= length + 30]
    a, _ = (roomy or gaps)[0]
    return a, a + length


def pick_one(
    cands: list[dict[str, Any]], history: list[dict[str, str]], today: date
) -> dict[str, Any] | None:
    """First candidate (already ordered by priority) that was not the pick on each of the two days
    before: never the same item three days running."""
    prev = {(today - timedelta(days=n)).isoformat() for n in (1, 2)}
    for c in cands:
        days = {h["date"] for h in history if h.get("key") == c["key"]}
        if not prev <= days:
            return c
    return None


# --- B22: clothing hint -------------------------------------------------------------------------


def out_window(events: list[dict[str, Any]], leave: dict[str, Any] | None) -> tuple[int, int]:
    ev = timed(events)
    start = mins(leave["time"]) if leave and leave.get("time") else (mins(ev[0]["start"]) if ev else 8 * 60)
    back = max(mins(e["end"]) for e in ev) + 30 if ev else 18 * 60
    return min(start, back), max(start, back)


def clothing(
    hourly: list[dict[str, Any]], events: list[dict[str, Any]], leave: dict[str, Any] | None, now_min: int = 0
) -> str:
    """Local rules over the hourly forecast between the actual out and back times."""
    if not hourly:
        return ""
    a, b = out_window(events, leave)
    a = max(a, now_min - 60) if now_min and now_min < b else a
    rows = [h for h in hourly if a // 60 <= h["h"] <= -(-b // 60)] or hourly
    tmin, tmax = min(h["temp"] for h in rows), max(h["temp"] for h in rows)
    rain, wind = max(h.get("rain", 0) for h in rows), max(h.get("wind", 0) for h in rows)
    layer = (
        "winter coat and gloves"
        if tmin <= 0
        else "warm coat"
        if tmin <= 7
        else "jacket"
        if tmin <= 13
        else "light jacket"
        if tmin <= 19
        else "no jacket"
        if tmax < 26
        else "light clothes"
    )
    bits = [layer]
    if rain >= 50:
        bits.append("umbrella")
    elif rain >= 30:
        bits.append("maybe an umbrella")
    if wind >= 45:
        bits.append("windy")
    when = f"{hm(a)}–{hm(b)}" if b - a >= 60 else "today"
    span = f"{round(tmin)}°C" if round(tmin) == round(tmax) else f"{round(tmin)}–{round(tmax)}°C"
    return f"Out {when}: {span}, {', '.join(bits)}"


# --- B30: closing line --------------------------------------------------------------------------

JOKE_EVERY_DAYS = 7
MAX_CLOSING = 110


def closing(options: dict[str, str | None], today: date, last_joke: date | None) -> tuple[str, str] | None:
    """One light line rotating countdown / on this day / inside joke (a joke at most weekly), capped."""
    order = ["countdown", "on_this_day", "joke"]
    avail = [k for k in order if options.get(k)]
    if "joke" in avail and last_joke is not None and (today - last_joke).days < JOKE_EVERY_DAYS:
        avail.remove("joke")
    if not avail:
        return None
    kind = avail[today.toordinal() % len(avail)]
    text = str(options[kind]).strip()
    return kind, text if len(text) <= MAX_CLOSING else text[: MAX_CLOSING - 1] + "…"


# --- B35: scoring and line budget ---------------------------------------------------------------

IMPORTANCE = {
    "alerts": 100,
    "travel": 95,
    "week": 92,
    "today": 90,
    "slept": 80,
    "tasks": 75,
    "todos": 70,
    "mail": 65,
    "jobs": 55,
    "for_you": 50,
    "health": 40,
    "markets": 30,
    "football": 25,
    "usage": 15,
    "selfcheck": 10,
}
FOLDABLE = ("markets", "football", "usage", "selfcheck")
"""Drop to the "More" fold unless notable."""
MODES = ("normal", "less", "notable", "off")


@dataclass
class Sec:
    key: str
    heading: str
    lines: list[str]
    why: str = ""
    notable: bool = False
    urgent: bool = False
    score: float = field(default=0.0)


def line_budget(now: datetime, appointments: int, overnight: int) -> int:
    """Lines the sections may use: more on weekdays, with appointments and with overnight results."""
    base = 10 if now.weekday() < 5 else 6
    return max(6, min(18, base + min(appointments, 4) + (3 if overnight else 0)))


def score(sec: Sec, changed: bool) -> float:
    """Importance + novelty / change vs yesterday (same content as yesterday and not urgent: pushed down)."""
    s = float(IMPORTANCE.get(sec.key, 50))
    if sec.urgent or sec.notable:
        s += 40
    return s + (15 if changed else -20)


def apply_budget(
    secs: list[Sec], budget: int, changed: set[str], prefs: dict[str, str] | None = None
) -> tuple[list[Sec], list[str]]:
    """(sections to show in score order, one-line folds for the rest). Empty sections vanish."""
    prefs = prefs or {}
    shown: list[Sec] = []
    folds: list[str] = []
    for s in secs:
        if not s.lines:
            continue
        mode = prefs.get(s.key, "normal")
        if mode == "off" and not s.urgent:
            continue
        if mode == "notable" and not (s.notable or s.urgent):
            continue
        if mode == "less":
            s.lines = s.lines[:2]
        if s.key in FOLDABLE and not (s.notable or s.urgent):
            folds.append(f"{s.heading}: {s.lines[0]}")
            continue
        s.score = score(s, s.key in changed)
        shown.append(s)
    shown.sort(key=lambda s: -s.score)
    used, keep = 0, []
    for s in shown:
        cost = min(len(s.lines), 4)
        if used + cost > budget and not s.urgent and keep:
            folds.append(f"{s.heading}: {s.lines[0]}")
            continue
        if len(s.lines) > 4:
            s.lines = s.lines[:3] + [f"… +{len(s.lines) - 3} more"]
        used += cost
        keep.append(s)
    return keep, folds


# --- text helpers --------------------------------------------------------------------------------

_TIME = re.compile(r"\b([01]?\d|2[0-3]):([0-5]\d)\b")


def first_time(text: str) -> str | None:
    m = _TIME.search(text)
    return f"{int(m[1]):02d}:{m[2]}" if m else None
