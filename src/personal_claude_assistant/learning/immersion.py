"""Immersion policy: which language a surface speaks right now, and why. Pure, no I/O."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

SURFACES = ("chat", "briefing", "notifications", "widgets", "voice")
SAFETY = frozenset({"warning", "approval", "money", "health"})


@dataclass(frozen=True)
class ImmersionState:
    surfaces: frozenset[str] = field(default_factory=frozenset)  # surfaces allowed to switch
    french_days: frozenset[int] = frozenset()  # weekdays, Monday=0
    full_switch: bool = False
    rescue_switch: bool = False  # feature enabled
    rescue_active_until: datetime | None = None  # aware datetime; None = not active


@dataclass(frozen=True)
class Decision:
    language: str  # 'fr' | 'de'
    reason: str
    bilingual: bool = False  # safety content: German line plus French line


def language_for(surface: str, now: datetime, state: ImmersionState) -> Decision:
    if surface in SAFETY:
        return Decision("de", "safety", bilingual=True)
    if state.full_switch:
        return Decision("fr", "full_switch")
    if surface not in state.surfaces:
        return Decision("de", "surface_off")
    if state.rescue_active_until is not None and now < state.rescue_active_until:
        return Decision("fr", "rescue")
    if now.weekday() in state.french_days:
        return Decision("fr", "french_day")
    return Decision("de", "default")


def rescue_due(now: datetime, state: ImmersionState, minutes_today: float, hour: int = 19) -> bool:
    """True when the streak-rescue switch should be turned on (evening and no real session yet)."""
    return (
        state.rescue_switch
        and not state.full_switch
        and minutes_today < 5
        and now.hour >= hour
        and (state.rescue_active_until is None or now >= state.rescue_active_until)
    )
