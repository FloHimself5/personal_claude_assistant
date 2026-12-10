"""FSRS-4.5 scheduler with default weights (pure Python, no dependency).

Ratings: 1 Again, 2 Hard, 3 Good, 4 Easy. A card is ``new`` (0), ``learning`` (1, after a lapse
or first Again) or ``review`` (2). No intra-day learning steps: Again re-queues in 10 minutes,
everything else is scheduled in whole days (>= 1).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timedelta

AGAIN, HARD, GOOD, EASY = 1, 2, 3, 4
NEW, LEARNING, REVIEW = 0, 1, 2

W = (0.4872, 1.4003, 3.7145, 13.8206, 5.1618, 1.2298, 0.8975, 0.031, 1.6474, 0.1367, 1.0461,
     2.1072, 0.0793, 0.3246, 1.587, 0.2272, 2.8755)  # fmt: skip
DECAY = -0.5
FACTOR = 19 / 81
REQUEST_RETENTION = 0.9
MAX_INTERVAL_DAYS = 365
AGAIN_DELAY = timedelta(minutes=10)


@dataclass(frozen=True)
class MemState:
    state: int = NEW
    stability: float = 0.0
    difficulty: float = 0.0
    due: datetime | None = None
    last_review: datetime | None = None
    reps: int = 0
    lapses: int = 0


def retrievability(elapsed_days: float, stability: float) -> float:
    """Probability of recall after ``elapsed_days`` for a memory with ``stability``."""
    if stability <= 0:
        return 0.0
    return (1 + FACTOR * max(elapsed_days, 0.0) / stability) ** DECAY


def interval_days(stability: float, retention: float = REQUEST_RETENTION) -> int:
    days = stability / FACTOR * (retention ** (1 / DECAY) - 1)
    return max(1, min(MAX_INTERVAL_DAYS, round(days)))


def _clamp_d(d: float) -> float:
    return min(10.0, max(1.0, d))


def _init_d(rating: int) -> float:
    return _clamp_d(W[4] - W[5] * (rating - 3))


def _next_d(d: float, rating: int) -> float:
    d1 = d - W[6] * (rating - 3)
    return _clamp_d(W[7] * _init_d(GOOD) + (1 - W[7]) * d1)


def _recall_s(d: float, s: float, r: float, rating: int) -> float:
    hard = W[15] if rating == HARD else 1.0
    easy = W[16] if rating == EASY else 1.0
    inc = math.exp(W[8]) * (11 - d) * s ** -W[9] * (math.exp((1 - r) * W[10]) - 1)
    return s * (1 + inc * hard * easy)


def _forget_s(d: float, s: float, r: float) -> float:
    return min(s, W[11] * d ** -W[12] * ((s + 1) ** W[13] - 1) * math.exp((1 - r) * W[14]))


def review(card: MemState, rating: int, now: datetime) -> MemState:
    """Return the new memory state after answering with ``rating`` at ``now``."""
    if rating not in (AGAIN, HARD, GOOD, EASY):
        raise ValueError(f"bad rating {rating}")
    if card.state == NEW or card.stability <= 0:
        s, d = W[rating - 1], _init_d(rating)
        lapses = card.lapses
    else:
        elapsed = (now - card.last_review).total_seconds() / 86400 if card.last_review else 0.0
        r = retrievability(elapsed, card.stability)
        d = _next_d(card.difficulty, rating)
        if rating == AGAIN:
            s, lapses = _forget_s(card.difficulty, card.stability, r), card.lapses + 1
        else:
            s, lapses = _recall_s(card.difficulty, card.stability, r, rating), card.lapses
    s = max(s, 0.1)
    if rating == AGAIN:
        state, due = LEARNING, now + AGAIN_DELAY
    else:
        state, due = REVIEW, now + timedelta(days=interval_days(s))
    return MemState(state, s, d, due, now, card.reps + 1, lapses)


def preview(card: MemState, now: datetime) -> dict[int, datetime]:
    """Next due time for each rating (for showing intervals on buttons)."""
    return {r: review(card, r, now).due for r in (AGAIN, HARD, GOOD, EASY)}  # type: ignore[misc]
