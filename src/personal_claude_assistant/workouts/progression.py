"""Progression rules (pure; no store, no clock): what to plan for the next session of one exercise.

Rules are optional per exercise. ``none`` (the default) repeats last time: the plan stays as it is.
``linear``: all planned reps done at the planned weight -> weight + ``step_kg``; a miss counts in ``fails``
and ``deload_after`` misses in a row cut the weight by ``deload_pct`` %. ``double`` (rep range
``rep_min``..``rep_max``): every set at ``rep_max`` -> weight + step and reps back to ``rep_min``; else each
set's target becomes its achieved reps + 1 (capped at ``rep_max``). Weights are kg and always rounded to the
step. Bodyweight, time and distance exercises never get a proposal (no weight to progress)."""

from __future__ import annotations

import math
from dataclasses import dataclass, replace
from typing import Any

KINDS = ("none", "linear", "double")
DEFAULT_STEP_KG = 2.5
DEFAULT_DELOAD_AFTER = 3
DEFAULT_DELOAD_PCT = 10.0
EPS = 1e-6


@dataclass(frozen=True)
class Rule:
    kind: str = "none"
    step_kg: float = DEFAULT_STEP_KG
    rep_min: int | None = None
    rep_max: int | None = None
    deload_after: int = DEFAULT_DELOAD_AFTER
    deload_pct: float = DEFAULT_DELOAD_PCT
    fails: int = 0

    @classmethod
    def from_dict(cls, d: dict[str, Any] | None) -> Rule:
        """Lenient reader for stored docs (bad values fall back to defaults); validation is in plan.py."""
        d = d or {}
        kind = d.get("kind") if d.get("kind") in KINDS else "none"

        def num(k: str, default: Any, conv: Any) -> Any:
            try:
                return conv(d[k]) if d.get(k) is not None else default
            except (TypeError, ValueError):
                return default

        step = num("step_kg", DEFAULT_STEP_KG, float)
        return cls(
            kind,
            step if step > 0 else DEFAULT_STEP_KG,
            num("rep_min", None, int),
            num("rep_max", None, int),
            max(1, num("deload_after", DEFAULT_DELOAD_AFTER, int)),
            num("deload_pct", DEFAULT_DELOAD_PCT, float),
            max(0, num("fails", 0, int)),
        )


@dataclass(frozen=True)
class Planned:
    reps: int | None = None
    weight_kg: float | None = None
    seconds: int | None = None
    metres: float | None = None
    type: str = "working"

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> Planned:
        return cls(
            d.get("reps"), d.get("weight_kg"), d.get("seconds"), d.get("metres"), d.get("type") or "working"
        )

    def as_dict(self) -> dict[str, Any]:
        return {
            "type": self.type, "reps": self.reps, "weight_kg": self.weight_kg,
            "seconds": self.seconds, "metres": self.metres,
        }  # fmt: skip


@dataclass(frozen=True)
class Done:
    """One logged working set of the finished session."""

    reps: int | None
    weight_kg: float | None = None
    target_reps: int | None = None
    """What the set was planned with (logged on the set); falls back to the template's planned reps."""


@dataclass(frozen=True)
class Outcome:
    sets: list[Planned]
    """The new working sets (same length as the planned working sets)."""
    fails: int
    action: str  # increase | deload | miss | reps | hold | skipped | none
    reason: str


def round_to_step(kg: float, step: float) -> float:
    step = step if step > 0 else DEFAULT_STEP_KG
    return round(math.floor(kg / step + 0.5 + EPS) * step, 3)  # half up (not banker's rounding)


def _with(p: Planned, kg: float | None = None, reps: int | None = None) -> Planned:
    """``p`` with a new weight (only when it has one) and/or new reps."""
    return replace(
        p,
        weight_kg=p.weight_kg if kg is None or p.weight_kg is None else kg,
        reps=p.reps if reps is None else reps,
    )


def propose(kind: str, rule: Rule, planned: list[Planned], done: list[Done]) -> Outcome:
    """``kind`` = exercise kind (weight|bodyweight|time|distance); ``planned``/``done``: working sets."""
    if rule.kind == "none" or kind != "weight" or not planned:
        why = "no rule: same as last time" if rule.kind == "none" else "no weight to progress"
        return Outcome(list(planned), rule.fails, "none", why)
    if not done:
        return Outcome(list(planned), rule.fails, "skipped", "not done this time")
    # a plan row without a weight takes the weight actually lifted in that row
    planned = [
        replace(p, weight_kg=done[i].weight_kg) if p.weight_kg is None and i < len(done) else p
        for i, p in enumerate(planned)
    ]
    return _linear(rule, planned, done) if rule.kind == "linear" else _double(rule, planned, done)


def _weight_ok(p: Planned, d: Done) -> bool:
    return d.weight_kg is None or p.weight_kg is None or d.weight_kg >= p.weight_kg - EPS


def _linear(rule: Rule, planned: list[Planned], done: list[Done]) -> Outcome:
    ok = len(done) >= len(planned)
    for i, p in enumerate(planned):
        if not ok:
            break
        target = done[i].target_reps or p.reps
        ok = (
            _weight_ok(p, done[i]) and done[i].reps is not None and (target is None or done[i].reps >= target)
        )
    if ok:
        nxt = [
            _with(p, round_to_step(p.weight_kg + rule.step_kg, rule.step_kg))
            if p.weight_kg is not None
            else p
            for p in planned
        ]
        return Outcome(nxt, 0, "increase", f"all sets done: +{rule.step_kg:g} kg")
    fails = rule.fails + 1
    if fails >= rule.deload_after:
        nxt = [
            _with(p, max(0.0, round_to_step(p.weight_kg * (1 - rule.deload_pct / 100), rule.step_kg)))
            if p.weight_kg is not None
            else p
            for p in planned
        ]
        return Outcome(nxt, 0, "deload", f"{fails} misses in a row: -{rule.deload_pct:g}%")
    return Outcome(
        list(planned), fails, "miss", f"missed ({fails} of {rule.deload_after}): same weight again"
    )


def _double(rule: Rule, planned: list[Planned], done: list[Done]) -> Outcome:
    top = rule.rep_max if rule.rep_max is not None else max((p.reps or 0 for p in planned), default=0)
    low = rule.rep_min if rule.rep_min is not None else min((p.reps or top for p in planned), default=top)
    if top <= 0:
        return Outcome(list(planned), rule.fails, "none", "no rep range")
    low = min(low, top)
    full = len(done) >= len(planned) and all(
        done[i].reps is not None and done[i].reps >= top and _weight_ok(p, done[i])
        for i, p in enumerate(planned)
    )
    if full:
        nxt = [
            _with(
                p,
                round_to_step(p.weight_kg + rule.step_kg, rule.step_kg) if p.weight_kg is not None else None,
                low,
            )
            for p in planned
        ]
        return Outcome(
            nxt, 0, "increase", f"all sets at {top} reps: +{rule.step_kg:g} kg, back to {low} reps"
        )
    nxt = []
    for i, p in enumerate(planned):
        got = done[i].reps if i < len(done) and done[i].reps is not None else p.reps
        nxt.append(_with(p, None, max(low, min((got or low) + 1, top))))
    changed = [a.reps for a in nxt] != [p.reps for p in planned]
    return Outcome(nxt, rule.fails, "reps" if changed else "hold", f"work up to {top} reps, then add weight")
