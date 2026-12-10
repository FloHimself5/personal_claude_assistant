"""Streak with freezes. Pure functions over :class:`StreakState`; the day is the local calendar day.

A freeze is earned for every 7-day run (max 2). A missed day consumes a freeze; a day listed in
``excused`` (calendar sick/vacation/travel) is bridged for free (auto-freeze).
"""

from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta, tzinfo

MAX_FREEZES = 2
FREEZE_EVERY = 7


@dataclass(frozen=True)
class StreakState:
    current: int = 0
    best: int = 0
    freezes: int = 0
    last_day: date | None = None  # last day covered (practised, frozen or excused)


def local_day(now: datetime, tz: tzinfo | None = None) -> date:
    """Calendar day of ``now`` in ``tz`` (system local time when None)."""
    return now.astimezone(tz).date()


def _bridge(state: StreakState, upto: date, excused: Collection[date]) -> StreakState:
    """Cover every day after ``last_day`` up to and including ``upto`` that had no activity."""
    cur, freezes, last = state.current, state.freezes, state.last_day
    if last is None:
        return state
    day = last + timedelta(days=1)
    while day <= upto:
        if cur > 0 and day not in excused:
            if freezes > 0:
                freezes -= 1
            else:
                cur = 0
        last = day
        day += timedelta(days=1)
    return replace(state, current=cur, freezes=freezes, last_day=last)


def evaluate(state: StreakState, today: date, excused: Collection[date] = ()) -> StreakState:
    """Settle missed days up to yesterday (today is still open)."""
    return _bridge(state, today - timedelta(days=1), excused)


def register_activity(state: StreakState, day: date, excused: Collection[date] = ()) -> StreakState:
    """Record a qualifying session on ``day``; idempotent for the same day."""
    state = _bridge(state, day - timedelta(days=1), excused)
    if state.last_day == day:
        return state
    cur = state.current + 1
    freezes = state.freezes
    if cur % FREEZE_EVERY == 0:
        freezes = min(MAX_FREEZES, freezes + 1)
    return StreakState(cur, max(state.best, cur), freezes, day)
