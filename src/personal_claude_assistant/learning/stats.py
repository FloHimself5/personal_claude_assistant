"""Progress numbers: weekly report, activity map, level per skill."""

from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta

from .fsrs import HARD
from .store import LearningStore

WEAK_TAG_MIN_REVIEWS = 3


def weekly_report(store: LearningStore, today: date, days: int = 7) -> dict:
    start = today - timedelta(days=days - 1)
    sessions = store.sessions_between(start, today)
    reviews = store.reviews_between(start, today)
    tags_of = {c.id: c.tags for c in store.all_cards()}
    good = sum(1 for _, _, r in reviews if r >= HARD)
    per_tag: dict[str, list[int]] = defaultdict(list)
    for cid, _, r in reviews:
        for t in tags_of.get(cid, []):
            per_tag[t].append(1 if r >= HARD else 0)
    weak = sorted(
        ((t, sum(v) / len(v)) for t, v in per_tag.items() if len(v) >= WEAK_TAG_MIN_REVIEWS),
        key=lambda x: (x[1], x[0]),
    )
    start_s = start.isoformat()
    new_words = store.db.execute("SELECT COUNT(*) FROM cards WHERE created >= ?", (start_s,)).fetchone()[0]
    return {
        "start": start,
        "end": today,
        "minutes": round(sum(s["minutes"] for s in sessions), 1),
        "sessions": len(sessions),
        "xp": sum(s["xp"] for s in sessions),
        "new_words": new_words,
        "reviews": len(reviews),
        "recall_pct": round(100 * good / len(reviews)) if reviews else None,
        "weak_tags": [t for t, rate in weak if rate < 0.8][:3],
        "levels": store.get_levels(),
    }


def activity_map(store: LearningStore, today: date, days: int = 84) -> list[dict]:
    """One entry per day, oldest first, with intensity 0-4 relative to the daily goal."""
    start = today - timedelta(days=days - 1)
    minutes: dict[date, float] = defaultdict(float)
    for s in store.sessions_between(start, today):
        minutes[s["day"]] += s["minutes"]
    goal = max(1, store.get_settings().daily_goal_min)
    out = []
    for i in range(days):
        d = start + timedelta(days=i)
        m = minutes.get(d, 0.0)
        ratio = m / goal
        level = 0 if m <= 0 else 1 if ratio < 0.34 else 2 if ratio < 0.67 else 3 if ratio < 1 else 4
        out.append({"day": d, "minutes": m, "intensity": level})
    return out


def levels(store: LearningStore) -> dict[str, str]:
    return store.get_levels()
