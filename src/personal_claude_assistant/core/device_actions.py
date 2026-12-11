"""Device actions: small structured commands the phone app runs for the assistant (timer, alarm, ...).

A reply carries them in a `Card(kind="action")`: ``data["actions"]`` is a list of action dicts (each has a
``type`` and a human ``summary``), ``data["auto"]`` says whether the app runs them at once (True) or shows a
confirm button first. The app runs every message's actions once. Documented in docs/app-api.md.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta
from typing import Any

from .interfaces import Card

DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
MAX_TIMER_MIN = 24 * 60
_TIME_RE = re.compile(r"^(\d{1,2}):(\d{2})$")


def set_timer(minutes: float, label: str = "", now: datetime | None = None) -> dict[str, Any]:
    """`{"type": "set_timer", "seconds", "label", "ends_at", "summary"}`; ValueError on a bad length."""
    if not isinstance(minutes, int | float) or isinstance(minutes, bool) or not 0 < minutes <= MAX_TIMER_MIN:
        raise ValueError("minutes must be between 0 and 1440")
    seconds = round(minutes * 60)
    label = " ".join(str(label or "").split())[:80]
    end = (now or datetime.now()) + timedelta(seconds=seconds)
    mins = f"{minutes:g}"
    summary = " · ".join(p for p in (f"⏱ {mins} min", label, f"ends {end:%H:%M}") if p)
    return {
        "type": "set_timer",
        "seconds": seconds,
        "label": label,
        "ends_at": f"{end:%H:%M}",
        "summary": summary,
    }


def parse_days(days: Any) -> list[str]:
    """ "weekdays" | "daily" | "mon,wed" | a list -> sorted weekday keys ([] = once)."""
    if not days:
        return []
    raw = days if isinstance(days, list | tuple) else str(days).replace(" ", "").lower().split(",")
    items = [str(d).strip().lower() for d in raw if str(d).strip()]
    if items in (["daily"], ["every day"], ["everyday"]):
        return list(DAYS)
    if items in (["weekdays"],):
        return list(DAYS[:5])
    if items in (["weekend"], ["weekends"]):
        return list(DAYS[5:])
    keys = [d[:3] for d in items]
    if not keys or any(k not in DAYS for k in keys):
        raise ValueError("days: weekdays | daily | weekend | mon,tue,...")
    return sorted(set(keys), key=DAYS.index)


def set_alarm(time: str, label: str = "", days: Any = None) -> dict[str, Any]:
    """`{"type": "set_alarm", "hour", "minute", "days", "label", "summary"}`; time is 24 h "HH:MM"."""
    m = _TIME_RE.match(str(time).strip())
    if not m or int(m.group(1)) > 23 or int(m.group(2)) > 59:
        raise ValueError("time must be HH:MM (24 h)")
    hour, minute = int(m.group(1)), int(m.group(2))
    keys = parse_days(days)
    label = " ".join(str(label or "").split())[:80]
    when = "" if not keys else (" daily" if len(keys) == 7 else " " + ",".join(keys))
    summary = " · ".join(p for p in (f"⏰ {hour:02d}:{minute:02d}{when}", label) if p)
    return {
        "type": "set_alarm",
        "hour": hour,
        "minute": minute,
        "days": keys,
        "label": label,
        "summary": summary,
    }


OPEN_APPS = {"spotify": "com.spotify.music"}
_SPOTIFY_URI = re.compile(r"^spotify:(track|album|artist|playlist|show|episode):[A-Za-z0-9]+$")


def open_app(app: str, uri: str | None = None, label: str = "") -> dict[str, Any]:
    """An `open_app` action: `app`, `package`, optional `uri`, `summary`; whitelisted apps only."""
    key = str(app).strip().lower()
    if key not in OPEN_APPS:
        raise ValueError("app must be one of: " + ", ".join(OPEN_APPS))
    if uri and not (key == "spotify" and _SPOTIFY_URI.match(uri)):
        raise ValueError("uri must be a spotify:<kind>:<id> link")
    label = " ".join(str(label or "").split())[:80]
    summary = " · ".join(p for p in (f"Open {key.capitalize()}", label) if p)
    action: dict[str, Any] = {"type": "open_app", "app": key, "package": OPEN_APPS[key], "summary": summary}
    if uri:
        action["uri"] = uri
    return action


def action_card(
    actions: list[dict[str, Any]], *, auto: bool = True, confirm_label: str = ""
) -> tuple[str, Card]:
    """(text, card) carrying `actions`. `auto=False`: the app asks first (button `confirm_label`)."""
    text = "\n".join(a["summary"] for a in actions)
    card = Card(
        title=text,
        kind="action",
        accent="default",
        data={"actions": actions, "auto": auto, "confirm_label": confirm_label or "Do it"},
    )
    return text, card
