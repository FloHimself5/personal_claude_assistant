"""Pure numbers over sets: estimated 1RM (Epley), volume, personal records, per-session points, weeks.

Warm-up sets never count (volume, PRs, top sets). A record needs history: the first session of an exercise
sets the baseline and is not a PR, so a new lift does not shower badges."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any

from .store import SetRow

RANGES = {"4w": 28, "3m": 91, "1y": 365, "all": None}


def e1rm(weight: float | None, reps: int | None) -> float | None:
    """Epley: w × (1 + reps/30); one rep is the weight itself. None without a weight or reps."""
    if not weight or not reps or reps < 1:
        return None
    return round(weight if reps == 1 else weight * (1 + reps / 30), 1)


def volume(sets: Iterable[SetRow]) -> float:
    """kg × reps over the working sets (bodyweight and warm-ups left out)."""
    return round(sum((s.weight_kg or 0) * (s.reps or 0) for s in sets if not s.warmup), 1)


@dataclass
class Records:
    weight: float = 0.0
    e1rm: float = 0.0
    reps: int = 0
    seconds: int = 0
    metres: float = 0.0
    reps_at: dict[float, int] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            k: v
            for k, v in {
                "weight_kg": self.weight,
                "e1rm": self.e1rm,
                "reps": self.reps,
                "seconds": self.seconds,
                "metres": self.metres,
            }.items()
            if v
        }


def pr_kinds(s: SetRow, best: Records) -> list[str]:
    """Which records `s` beats (compared with `best`, the earlier sets)."""
    if s.warmup:
        return []
    out: list[str] = []
    if s.weight_kg and s.reps:
        if best.weight and s.weight_kg > best.weight:
            out.append("weight")
        e = e1rm(s.weight_kg, s.reps) or 0
        if best.e1rm and e > best.e1rm + 0.05:
            out.append("e1rm")
        prev = best.reps_at.get(s.weight_kg)
        if prev and s.reps > prev and "weight" not in out:
            out.append("reps")
    elif s.reps:
        if best.reps and s.reps > best.reps:
            out.append("reps")
    elif s.seconds:
        if best.seconds and s.seconds > best.seconds:
            out.append("time")
    elif s.metres and best.metres and s.metres > best.metres:
        out.append("distance")
    return out


def absorb(s: SetRow, best: Records) -> None:
    if s.warmup:
        return
    if s.weight_kg and s.reps:
        best.weight = max(best.weight, s.weight_kg)
        best.e1rm = max(best.e1rm, e1rm(s.weight_kg, s.reps) or 0)
        best.reps_at[s.weight_kg] = max(best.reps_at.get(s.weight_kg, 0), s.reps)
    elif s.reps:
        best.reps = max(best.reps, s.reps)
    elif s.seconds:
        best.seconds = max(best.seconds, s.seconds)
    elif s.metres:
        best.metres = max(best.metres, s.metres)


def walk(sets: list[SetRow]) -> tuple[dict[int, list[str]], dict[int, Records]]:
    """Chronological sets (any exercises) -> ({set id: PR kinds}, {exercise id: all-time records}).
    A set can be a PR only once an earlier workout had the same exercise."""
    bests: dict[int, Records] = {}
    first_workout: dict[int, int] = {}
    prs: dict[int, list[str]] = {}
    for s in sets:
        best = bests.setdefault(s.exercise_id, Records())
        first = first_workout.setdefault(s.exercise_id, s.workout_id)
        if first != s.workout_id and (kinds := pr_kinds(s, best)):
            prs[s.id] = kinds
        absorb(s, best)
    return prs, bests


def records_before(sets: list[SetRow], workout_id: int) -> tuple[Records, bool]:
    """Records from the sets of other (earlier) workouts, and whether there were any."""
    best = Records()
    seen = False
    for s in sets:
        if s.workout_id == workout_id:
            continue
        seen = True
        absorb(s, best)
    return best, seen


def session_points(sets: list[SetRow], prs: dict[int, list[str]]) -> list[dict[str, Any]]:
    """One exercise's sets -> per-workout points, oldest first:
    {workout_id, date, top_weight, e1rm, volume, best_reps, sets, pr}."""
    by: dict[int, list[SetRow]] = {}
    for s in sets:
        by.setdefault(s.workout_id, []).append(s)
    out = []
    for wid, rows in by.items():
        work = [s for s in rows if not s.warmup] or rows
        weights = [s.weight_kg for s in work if s.weight_kg]
        e1 = [x for s in work if (x := e1rm(s.weight_kg, s.reps)) is not None]
        out.append(
            {
                "workout_id": wid,
                "date": rows[0].done_at[:10],
                "top_weight": max(weights) if weights else None,
                "e1rm": max(e1) if e1 else None,
                "volume": volume(rows),
                "best_reps": max((s.reps or 0) for s in work) or None,
                "best_seconds": max((s.seconds or 0) for s in work) or None,
                "sets": len([s for s in rows if not s.warmup]),
                "pr": any(s.id in prs for s in rows),
            }
        )
    return sorted(out, key=lambda p: (p["date"], p["workout_id"]))


def since_for(range_: str, today: date) -> date | None:
    days = RANGES.get(range_, RANGES["3m"])
    return None if days is None else today - timedelta(days=days)


def week_start(d: date) -> date:
    return d - timedelta(days=d.weekday())


def weeks(
    workouts: list[tuple[int, str]], sets: list[SetRow], today: date, n: int | None
) -> list[dict[str, Any]]:
    """[(workout id, started_at)] + their sets -> per ISO week (Monday), oldest first, empty weeks
    included: {week, sessions, sets, volume}. `n` = how many weeks back (None = from the first workout)."""
    if not workouts and n is None:
        return []
    first = week_start(min(datetime.fromisoformat(a).date() for _, a in workouts)) if workouts else today
    start = week_start(today - timedelta(weeks=n - 1)) if n is not None else first
    rows: dict[date, dict[str, Any]] = {}
    d = start
    while d <= today:
        rows[d] = {"week": d.isoformat(), "sessions": 0, "sets": 0, "volume": 0.0}
        d += timedelta(days=7)
    wk: dict[int, date] = {}
    for wid, at in workouts:
        w = week_start(datetime.fromisoformat(at).date())
        wk[wid] = w
        if w in rows:
            rows[w]["sessions"] += 1
    for s in sets:
        w = wk.get(s.workout_id)
        if w in rows and not s.warmup:
            rows[w]["sets"] += 1
            rows[w]["volume"] = round(rows[w]["volume"] + (s.weight_kg or 0) * (s.reps or 0), 1)
    return list(rows.values())
