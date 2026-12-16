"""Workout events for the core event bus (plug-ins, reminders and autonomy can subscribe).

Topics ``workouts.started`` and ``workouts.finished``. Payloads carry no sets, weights or notes: only the
kind of session, its times, duration and counts."""

from __future__ import annotations

from dataclasses import dataclass

from ..core.events import register_topic

STARTED = "workouts.started"
FINISHED = "workouts.finished"

register_topic(STARTED, "workouts/WorkoutEvent: a workout was started (kind, title, started_at, source).")
register_topic(
    FINISHED,
    "workouts/WorkoutEvent: a workout was finished (kind, title, started_at, finished_at, minutes, "
    "exercises, sets, template_id, proposals, increases, deloads; counts only).",
)


@dataclass(frozen=True)
class WorkoutEvent:
    topic: str  # STARTED or FINISHED
    kind: str  # "started" | "finished"
    workout_id: int
    title: str
    started_at: str
    finished_at: str = ""
    minutes: int = 0
    exercises: int = 0
    sets: int = 0
    source: str = ""
    template_id: int | None = None
    proposals: int = 0
    """Finished only: how many exercises got a next-weight proposal (counts only, never weights)."""
    increases: int = 0
    deloads: int = 0
