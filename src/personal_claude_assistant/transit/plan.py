"""Pure leave-by logic: which events need a trip, which connection to take, and the message texts.

Only public-transport times are used. A travel-time provider (walking/bike/car routing) could plug in
at `choose` / `Trip.from_journey`: compute its own leave-by and keep the earlier of the two."""

from __future__ import annotations

import math
import re
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, tzinfo
from typing import Any

from .client import Journey, Place

ONLINE = re.compile(
    r"https?://|\bteams\b|zoom|meet\.google|google meet|webex|skype|\bonline\b|virtual|"
    r"\bvideo ?call\b|\bjitsi\b|whereby|\bdiscord\b|\bphone\b|\btelefon",
    re.I,
)
SHIFT_MINUTES = 5
CHECKPOINTS = (30, 10)
"""Minutes before the leave-by time at which delays are re-checked."""


def _norm(s: str) -> str:
    return " ".join(re.sub(r"[\W_]+", " ", s.lower()).split())


def skip_reason(event: Any, home: str = "") -> str | None:
    """Why an event gets no trip (None = plan one): all-day, no location, online, at home."""
    if getattr(event, "all_day", False):
        return "all-day"
    loc = (getattr(event, "location", "") or "").strip()
    if not loc:
        return "no location"
    if ONLINE.search(loc):
        return "online"
    if home and (_norm(loc) == _norm(home) or _norm(loc) in ("home", "zuhause", "daheim")):
        return "at home"
    return None


def distance_km(a: Place, b: Place) -> float | None:
    if None in (a.lat, a.lon, b.lat, b.lon):
        return None
    la1, lo1, la2, lo2 = map(math.radians, (a.lat, a.lon, b.lat, b.lon))  # type: ignore[arg-type]
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 6371 * 2 * math.asin(math.sqrt(h))


def same_place(a: Place, b: Place, km: float = 0.3) -> bool:
    if a.id and b.id and a.id == b.id:
        return True
    d = distance_km(a, b)
    return d is not None and d < km


def choose(journeys: list[Journey], target: datetime) -> Journey | None:
    """Latest-departing, not cancelled journey that arrives by `target`; else the earliest arrival."""
    ok = [j for j in journeys if j.departure and j.arrival and not j.cancelled]
    fits = [j for j in ok if j.arrival <= target]  # type: ignore[operator]
    if fits:
        return max(fits, key=lambda j: j.departure)  # type: ignore[arg-type,return-value]
    return min(ok, key=lambda j: j.arrival) if ok else None  # type: ignore[arg-type,return-value]


def hm(dt: datetime | None, tz: tzinfo | None) -> str:
    return f"{dt.astimezone(tz):%H:%M}" if dt else "?"


def delay_text(delay: int | None) -> str:
    if delay is None:
        return ""
    return "on time" if delay <= 0 else f"+{delay} min delay"


def journey_line(j: Journey, tz: tzinfo | None) -> str:
    rides = j.rides
    lines = " → ".join(r.line or "?" for r in rides) or "walk"
    first = j.first_ride
    delay = f" ({delay_text(first.delay_min)})" if first and first.delay_min is not None else ""
    changes = max(0, len(rides) - 1)
    ch = f", {changes} change{'s' if changes != 1 else ''}" if changes else ""
    cancelled = " ❌ cancelled" if j.cancelled else ""
    stop = f" from {first.origin}" if first and first.origin else ""
    return f"{hm(j.departure, tz)}–{hm(j.arrival, tz)} · {lines}{stop}{delay}{ch}{cancelled}"


@dataclass
class Trip:
    """A planned trip for one calendar event (stored as JSON in the kv table)."""

    event_id: str
    title: str
    start: str
    target: str
    """Arrive-by time (start − buffer), ISO."""
    dest: dict[str, Any]
    leave_by: str
    line: str = ""
    stop: str = ""
    ride_departure: str = ""
    delay_min: int | None = None
    cancelled: bool = False
    refresh: str | None = None
    notified_leave_by: str = ""
    """Last leave-by time the user was told (briefing/reminder/shift note)."""
    reminded: bool = False
    checks: list[int] = field(default_factory=list)
    live_sig: str = ""
    """What the last live leave-by update showed (an update is sent only when it changes)."""
    live_done: bool = False

    @classmethod
    def from_journey(cls, event: Any, dest: Place, target: datetime, j: Journey) -> Trip:
        t = cls(
            event_id=str(event.id),
            title=str(event.title),
            start=event.start.isoformat(),
            target=target.isoformat(),
            dest=dest.to_json(),
            leave_by="",
        )
        t.apply(j)
        t.notified_leave_by = t.leave_by
        return t

    def apply(self, j: Journey) -> None:
        first = j.first_ride
        self.leave_by = j.departure.isoformat() if j.departure else self.leave_by
        self.line = first.line if first else ""
        self.stop = first.origin if first else ""
        self.ride_departure = first.departure.isoformat() if first and first.departure else ""
        self.delay_min = first.delay_min if first else None
        self.cancelled = j.cancelled
        self.refresh = j.refresh_token

    def to_json(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_json(cls, d: dict[str, Any]) -> Trip:
        return cls(**{k: v for k, v in d.items() if k in cls.__dataclass_fields__})

    def dt(self, attr: str) -> datetime | None:
        v = getattr(self, attr)
        return datetime.fromisoformat(v) if v else None

    def ride_text(self, tz: tzinfo | None) -> str:
        if not self.line:
            return "walk"
        delay = delay_text(self.delay_min)
        stop = f" from {self.stop}" if self.stop else ""
        return f"{self.line} {hm(self.dt('ride_departure'), tz)}{stop}{', ' + delay if delay else ''}"


def reminder_text(t: Trip, tz: tzinfo | None) -> str:
    return f"🚆 Leave by {hm(t.dt('leave_by'), tz)} for {t.title} — {t.ride_text(tz)}"


def briefing_text(t: Trip, tz: tzinfo | None) -> str:
    return f"🚆 {t.title} {hm(t.dt('start'), tz)}: leave by {hm(t.dt('leave_by'), tz)} — {t.ride_text(tz)}"


def shifted(t: Trip) -> bool:
    """Leave-by moved by at least SHIFT_MINUTES from what the user was last told."""
    new, old = t.dt("leave_by"), t.dt("notified_leave_by")
    if new is None or old is None:
        return False
    return abs(new - old) >= timedelta(minutes=SHIFT_MINUTES)


def shift_text(t: Trip, tz: tzinfo | None) -> str:
    return (
        f"⏱ Leave-by moved for {t.title}: now {hm(t.dt('leave_by'), tz)} "
        f"(was {hm(t.dt('notified_leave_by'), tz)}) — {t.ride_text(tz)}"
    )


def cancel_text(old_line: str, t: Trip | None, title: str, tz: tzinfo | None) -> str:
    head = f"❌ {old_line or 'Your connection'} for {title} was cancelled"
    if t is None:
        return head + " — no alternative found, check the DB app."
    return f"{head} — new: leave by {hm(t.dt('leave_by'), tz)}, {t.ride_text(tz)}"


def live_data(t: Trip, tz: tzinfo | None, state: str = "active", lead: int = 30) -> dict[str, Any]:
    """The live leave-by payload of a trip (one stable id per event): leave time, the ride, delay, arrival."""
    dest = t.dest or {}
    return {
        "id": f"leave:{t.event_id}",
        "state": state,
        "mode": "transit",
        "title": t.title,
        "depart_at": t.leave_by,
        "starts_at": (t.dt("leave_by") - timedelta(minutes=lead)).isoformat() if t.leave_by else "",
        "ride_at": t.ride_departure,
        "line": t.line,
        "from": t.stop,
        "delay_min": t.delay_min,
        "arrive_at": t.target,
        "dest": {"name": dest.get("name", ""), "lat": dest.get("lat"), "lon": dest.get("lon")},
    }


def live_signature(live: dict[str, Any]) -> str:
    """The parts of a live update the user would notice (a changed time or delay), not the clock."""
    return "|".join(str(live.get(k)) for k in ("state", "depart_at", "ride_at", "line", "delay_min"))


def live_text(t: Trip, tz: tzinfo | None) -> str:
    """'Leave 8:12 · S6 8:21 from X, +3 min delay' (the plain-text body of a live update)."""
    leave = f"Leave {hm(t.dt('leave_by'), tz).lstrip('0')}"
    return f"{leave} · {t.ride_text(tz)}" if t.line else leave
