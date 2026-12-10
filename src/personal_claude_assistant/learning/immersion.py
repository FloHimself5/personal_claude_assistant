"""Immersion policy: which language a surface speaks right now, and why. Pure, no I/O."""

from __future__ import annotations

import hashlib
import random
from dataclasses import dataclass, field
from datetime import date, datetime

SURFACES = ("chat", "briefing", "notifications", "widgets", "voice")
SAFETY = frozenset({"warning", "approval", "money", "health"})


@dataclass(frozen=True)
class ImmersionState:
    surfaces: frozenset[str] = field(default_factory=frozenset)  # surfaces allowed to switch
    french_days: frozenset[int] = frozenset()  # weekdays, Monday=0
    full_switch: bool = False
    rescue_switch: bool = False  # feature enabled
    rescue_active_until: datetime | None = None  # aware datetime; None = not active
    random_per_week: int = 0  # random French days per ISO week (0 = off)
    paused_until: datetime | None = None  # "not today": German everywhere until then
    enabled_on: date | None = None  # day learning was first enabled (no rescue that day)
    recent_session: bool = True  # a session within the last 3 days (rescue only then)
    language: str = "fr"  # seed for the random days


@dataclass(frozen=True)
class Decision:
    language: str  # 'fr' | 'de'
    reason: str
    bilingual: bool = False  # safety content: German line plus French line


def random_french_days(year: int, week: int, per_week: int, language: str = "fr") -> frozenset[int]:
    """Weekdays (Monday=0) that are French in an ISO week: seeded, so every caller and restart agrees.

    Below 4 per week no two are adjacent; Sunday is then left out so weeks never touch either.
    """
    per_week = max(0, min(7, per_week))
    if not per_week:
        return frozenset()
    seed = int.from_bytes(hashlib.sha256(f"{year}-{week}-{language}".encode()).digest()[:8], "big")
    rng = random.Random(seed)
    spaced = per_week < 4
    order = list(range(6 if spaced else 7))
    rng.shuffle(order)
    picked: list[int] = []
    for d in order:
        if len(picked) < per_week and not (spaced and any(abs(d - p) == 1 for p in picked)):
            picked.append(d)
    for d in range(7):  # not enough spaced days (cannot happen below 4): fill up
        if len(picked) < per_week and d not in picked:
            picked.append(d)
    return frozenset(picked)


def is_french_day(day: date, state: ImmersionState) -> bool:
    """Scheduled French day (fixed weekdays or the random pick), ignoring pause and surfaces."""
    if day.weekday() in state.french_days:
        return True
    if state.random_per_week:
        iso = day.isocalendar()
        return day.weekday() in random_french_days(iso[0], iso[1], state.random_per_week, state.language)
    return False


def language_for(surface: str, now: datetime, state: ImmersionState) -> Decision:
    if surface in SAFETY:
        return Decision("de", "safety", bilingual=True)
    if state.paused_until is not None and now < state.paused_until:
        return Decision("de", "paused")
    if state.full_switch:
        return Decision("fr", "full_switch")
    if surface not in state.surfaces:
        return Decision("de", "surface_off")
    if state.rescue_active_until is not None and now < state.rescue_active_until:
        return Decision("fr", "rescue")
    if is_french_day(now.date(), state):
        return Decision("fr", "french_day")
    return Decision("de", "default")


def rescue_due(now: datetime, state: ImmersionState, minutes_today: float, hour: int = 19) -> bool:
    """True when the streak-rescue switch should be turned on (evening and no real session yet)."""
    return (
        state.rescue_switch
        and not state.full_switch
        and minutes_today < 5
        and now.hour >= hour
        and state.enabled_on is not None
        and now.date() > state.enabled_on  # never on the day learning was switched on
        and state.recent_session  # no session lately: that would be nagging, not rescuing
        and not (state.paused_until is not None and now < state.paused_until)
        and (state.rescue_active_until is None or now >= state.rescue_active_until)
    )
