"""B11/B12 timing of the brief2 briefing: the day's delivery state, the wake window, the commute anchor.

The server prepares the facts at ``prepare_at`` and holds them; the phone's wake event delivers the brief
(``POST /briefing/wake``), the ``latest`` time is the fallback, a weekday commute may anchor it earlier.
Everything is once per day: ``BriefDay`` lives in the kv store."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any

from ..board.store import KvStore
from ..config import BriefingConfig
from .brief_rules import hm, mins

REASONS = ("alarm_dismissed", "first_unlock", "sleep_end")
KEY = "brief:day"
NUDGE_WINDOW_MIN = 20
"""The leave-by is re-checked this long before it (once every `RECHECK_SECONDS`)."""
NUDGE_LEAD_MIN = 10
RECHECK_SECONDS = 120


def window(cfg: BriefingConfig) -> tuple[int, int]:
    a, _, b = cfg.wake_window.partition("-")
    return mins(a), mins(b)


def in_window(cfg: BriefingConfig, now: datetime) -> bool:
    a, b = window(cfg)
    return a <= now.hour * 60 + now.minute <= b


def anchor_time(cfg: BriefingConfig, now: datetime, leave: dict[str, Any] | None) -> datetime | None:
    """Delivery time by the commute: leave-by minus the lead (weekdays only; never before the window)."""
    if not cfg.commute_anchor or now.weekday() >= 5 or not leave or not leave.get("time"):
        return None
    a, _ = window(cfg)
    at = max(mins(str(leave["time"])) - cfg.commute_lead, a)
    return datetime.combine(now.date(), datetime.min.time()) + timedelta(minutes=at)


@dataclass
class BriefDay:
    date: str = ""
    prepared: bool = False
    leave: dict[str, Any] | None = None
    """Leave-by known at preparation time (the commute anchor)."""
    delivered: str = ""
    """Delivery trigger (a wake reason, ``commute``, ``latest`` or ``manual``); empty = not yet."""
    delivered_at: str = ""
    leave_at_brief: str = ""
    nudged: bool = False
    woke: str = ""
    extra: dict[str, Any] = field(default_factory=dict)


class DayState:
    def __init__(self, kv: KvStore) -> None:
        self.kv = kv

    def get(self, today: date) -> BriefDay:
        try:
            raw = json.loads(self.kv.get(KEY) or "{}")
        except ValueError:
            raw = {}
        if raw.get("date") != today.isoformat():
            return BriefDay(date=today.isoformat())
        known = BriefDay.__dataclass_fields__
        return BriefDay(**{k: v for k, v in raw.items() if k in known})

    def put(self, day: BriefDay) -> None:
        self.kv.set(KEY, json.dumps(day.__dict__))


def nudge_text(old: str, new: str, via: str, now: datetime) -> str | None:
    """ "Leave in 10 min (08:14): train +4" — only when the leave-by moved and has not passed."""
    if old == new or not new:
        return None
    left = mins(new) - (now.hour * 60 + now.minute)
    if left < 0:
        return None
    delta = mins(new) - mins(old) if old else 0
    what = {"train": "train", "car": "car"}.get(via, via or "route")
    sign = f" {delta:+d}" if delta else ""
    return f"Leave in {left} min ({hm(mins(new))}): {what}{sign}"
