"""Daily session: due cards first, plus one new item; results become XP and streak progress."""

from __future__ import annotations

from collections.abc import Collection, Sequence
from dataclasses import dataclass
from datetime import date, datetime

from . import fsrs
from .store import Card, LearningStore
from .streak import StreakState, register_activity

DUE_CAP = 20
XP_PER_RECALL = 2
STREAK_MIN_MINUTES = 5.0  # a day counts for the streak (and ends the rescue switch) from here


@dataclass
class NewItem:
    kind: str  # 'lesson' | 'story' | 'card'
    ref: str | int  # unit step / story id / card id


@dataclass
class SessionPlan:
    due: list[Card]
    new_item: NewItem | None
    due_total: int  # due cards beyond the cap are not lost, just later


def build_session(
    store: LearningStore,
    now: datetime,
    *,
    path: Sequence[str] = (),
    stories: Sequence[str] = (),
    cap: int = DUE_CAP,
) -> SessionPlan:
    """Due cards (capped) plus one new item: next lesson-path step, else next story, else a new card."""
    # path/story positions live in the settings table
    raw = store.db.execute("SELECT key, value FROM settings WHERE key IN ('path_pos','story_pos')")
    pos = {k: int(v) for k, v in raw.fetchall()}
    item: NewItem | None = None
    if pos.get("path_pos", 0) < len(path):
        item = NewItem("lesson", path[pos.get("path_pos", 0)])
    elif pos.get("story_pos", 0) < len(stories):
        item = NewItem("story", stories[pos.get("story_pos", 0)])
    elif cards := store.new_cards(1):
        item = NewItem("card", cards[0].id)
    return SessionPlan(store.due_cards(now, cap), item, store.count_due(now))


def advance_new_item(store: LearningStore, item: NewItem) -> None:
    """Mark the new item done so the next session offers the following one."""
    key = {"lesson": "path_pos", "story": "story_pos"}.get(item.kind)
    if key is None:
        return
    with store.db:
        store.db.execute(
            "INSERT INTO settings VALUES (?, '1') ON CONFLICT(key) DO UPDATE SET"
            " value = CAST(CAST(value AS INTEGER) + 1 AS TEXT)",
            (key,),
        )


def review_card(store: LearningStore, card_id: int, rating: int, now: datetime, day: date) -> Card:
    card = store.get_card(card_id)
    if card is None:
        raise KeyError(card_id)
    mem = fsrs.review(card.mem, rating, now)
    store.save_review(card_id, mem, rating, day, now)
    card.mem = mem
    return card


def xp_for(correct: int, minutes: float) -> int:
    """XP rewards successful recall and time on task, never raw taps."""
    return correct * XP_PER_RECALL + int(minutes)


@dataclass
class SessionResult:
    xp: int
    minutes_today: float
    goal_min: int
    goal_progress: float  # 0..1
    streak: StreakState
    rescue_cleared: bool


def finish_session(
    store: LearningStore,
    *,
    day: date,
    minutes: float,
    ratings: Sequence[int] = (),
    skill: str = "read",
    excused: Collection[date] = (),
) -> SessionResult:
    """Log a finished session (card ratings already saved via :func:`review_card`)."""
    correct = sum(1 for r in ratings if r >= fsrs.HARD)
    xp = xp_for(correct, minutes)
    store.add_session(day, minutes, xp, skill, len(ratings), correct)
    total = store.minutes_on(day)
    st = store.get_streak()
    s = store.get_settings()
    if total >= min(STREAK_MIN_MINUTES, float(s.daily_goal_min)):
        st = register_activity(st, day, excused)
        store.save_streak(st)
    cleared = False
    if total >= STREAK_MIN_MINUTES and s.rescue_active_until is not None:
        store.update_settings(rescue_active_until=None)
        cleared = True
    return SessionResult(xp, total, s.daily_goal_min, min(1.0, total / s.daily_goal_min), st, cleared)


def goal_progress(store: LearningStore, day: date) -> float:
    goal = store.get_settings().daily_goal_min
    return min(1.0, store.minutes_on(day) / goal) if goal else 1.0
