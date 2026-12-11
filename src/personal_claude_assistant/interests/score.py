"""Local scoring (no model, zero tokens): score = strength x event weight x freshness x nearness.

Strength is 1-3 (casual / fan / big fan), so a big fan needs less to reach the brief. An event scoring at
least the threshold (default 0.5) is a "For you" candidate; the brief shows the best few."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .model import Event, Interest

WEIGHTS: dict[str, float] = {
    "match_today": 0.9,
    "match_soon": 0.7,
    "result": 0.6,
    "table": 0.5,
    "release": 0.8,
    "show_near": 0.9,
    "sale_start": 1.0,
    "price_target": 0.9,
    "episode": 0.8,
    "show_ended": 0.7,
    "transfer": 0.6,
    "move": 0.9,
    "high52": 0.7,
    "low52": 0.7,
    "news": 0.4,
}
DEFAULT_WEIGHT = 0.4
HALF_LIFE_H = 24.0
"""Freshness halves every 24 h after the event (or after the "soon" window for upcoming ones)."""
SOON_H = 36.0
"""Upcoming events within this many hours count as fully fresh."""

RULES = (
    "score = strength (1-3) x event weight x freshness x nearness; {thr} or more -> For you "
    "(best {n} in the brief). Freshness halves every 24 h; nearness 1 = no place involved or in town."
)


@dataclass
class Score:
    value: float
    strength: int
    weight: float
    freshness: float
    nearness: float

    def as_dict(self) -> dict[str, Any]:
        return {
            "score": round(self.value, 3), "strength": self.strength, "weight": self.weight,
            "freshness": round(self.freshness, 3), "nearness": self.nearness,
        }  # fmt: skip


def freshness(ts: float, now: float) -> float:
    age_h = (now - ts) / 3600
    if age_h >= 0:
        return 0.5 ** (age_h / HALF_LIFE_H)
    ahead = -age_h
    return 1.0 if ahead <= SOON_H else 0.5 ** ((ahead - SOON_H) / HALF_LIFE_H)


def score(interest: Interest, event: Event, now: float) -> Score:
    weight = WEIGHTS.get(event.type, DEFAULT_WEIGHT)
    near = float(event.payload.get("nearness", 1.0))
    fresh = freshness(event.ts, now)
    return Score(interest.strength * weight * fresh * near, interest.strength, weight, fresh, near)
