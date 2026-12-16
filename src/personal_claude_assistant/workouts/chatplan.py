"""Chat helpers on top of the service: fill planned rows, progress line, next-up type, proposal text.

Pure reads/derivations; the writes stay in service.py. Rotation = list order of the types, after the type
of the most recently started workout that had one."""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from typing import TYPE_CHECKING, Any

from .parse import SetIn
from .store import Exercise, Workout

if TYPE_CHECKING:
    from .service import WorkoutService


def _working(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [r for r in rows if (r.get("type") or "working") == "working"]


def _as_sets(rows: list[dict[str, Any]]) -> list[SetIn]:
    return [SetIn(r.get("weight_kg"), r.get("reps"), r.get("seconds"), r.get("metres")) for r in rows]


def planned_rows(svc: WorkoutService, w: Workout, eid: int) -> tuple[list[dict[str, Any]], str | None]:
    """(working rows planned for ``eid``, superset tag); ([], None) for free workouts."""
    t = svc.store.template(w.template_id) if w.template_id is not None else None
    if t is None:
        return [], None
    for it in t.items:
        if int(it["exercise_id"]) == eid:
            return _working(it["sets"]), it.get("superset")
    return [], None


def done_count(svc: WorkoutService, w: Workout, eid: int) -> int:
    return sum(1 for s in svc.store.sets_of(w.id) if s.exercise_id == eid and not s.warmup)


def fill_plan(svc: WorkoutService, w: Workout | None, ex: Exercise, sets: list[SetIn]) -> list[SetIn]:
    """Sets for the next open planned rows get the row's targets; sets beyond the plan stay plain."""
    if w is None or not sets:
        return sets
    rows, ss = planned_rows(svc, w, ex.id)
    if not rows:
        return sets
    k = done_count(svc, w, ex.id)
    out = []
    for i, s in enumerate(sets):
        if s.warmup or k + i >= len(rows):
            out.append(s)
            continue
        r = rows[k + i]
        out.append(replace(s, target_reps=r.get("reps"), target_weight=r.get("weight_kg"), superset=ss))
    return out


def _row_text(svc: WorkoutService, r: dict[str, Any]) -> str:
    from .service import describe_sets

    return describe_sets(_as_sets([r]), svc.unit)


def progress(svc: WorkoutService, w: Workout, ex: Exercise, lang: str = "en") -> str:
    """ "Bench: 3/3 sets done, next: Squat 5×5 · 100 kg"; "" when the workout has no plan for it."""
    rows, _ = planned_rows(svc, w, ex.id)
    if not rows:
        return ""
    de = lang == "de"
    n = done_count(svc, w, ex.id)
    line = f"{ex.name(lang)}: {n}/{len(rows)} " + ("Sätze erledigt" if de else "sets done")
    nxt_label = ", als Nächstes: " if de else ", next: "
    if n < len(rows):
        return line + nxt_label + _row_text(svc, rows[n])
    t = svc.store.template(w.template_id) if w.template_id is not None else None
    for it in t.items if t else []:
        e = svc.store.exercise(int(it["exercise_id"]))
        rs = _working(it["sets"])
        if e is not None and rs and (k := done_count(svc, w, e.id)) < len(rs):
            return line + nxt_label + f"{e.name(lang)} {_row_text(svc, rs[k])}"
    return line + (", Plan komplett" if de else ", plan complete")


def plan_text(svc: WorkoutService, w: Workout, lang: str = "en") -> str:
    """The plan of the workout's type, one line per exercise (for "start push day")."""
    from .service import describe_sets

    t = svc.store.template(w.template_id) if w.template_id is not None else None
    if t is None:
        return ""
    lines = []
    for it in t.items:
        e = svc.store.exercise(int(it["exercise_id"]))
        if e is None:
            continue
        sets = _as_sets(_working(it["sets"]))
        lines.append(f"- {e.name(lang)}: {describe_sets(sets, svc.unit) if sets else '-'}")
    return "\n".join(lines)


def next_up(svc: WorkoutService, today: date) -> dict[str, Any] | None:
    """{name, template_id, last_done_days|None} of the next type in rotation; None when there are no types
    or a workout was already started today."""
    ts = sorted(svc.store.templates(), key=lambda t: t.id)
    if not ts:
        return None
    ws = svc.store.workouts(50)
    if any(w.started_at[:10] == today.isoformat() for w in ws):
        return None
    last_t = next((w.template_id for w in ws if w.template_id is not None), None)
    ids = [t.id for t in ts]
    t = ts[(ids.index(last_t) + 1) % len(ts)] if last_t in ids else ts[0]
    done = next((w for w in ws if w.template_id == t.id), None)
    days = (today - date.fromisoformat(done.started_at[:10])).days if done else None
    return {"name": t.name, "template_id": t.id, "last_done_days": days}


def next_up_line(svc: WorkoutService, today: date) -> str | None:
    n = next_up(svc, today)
    if n is None:
        return None
    d = n["last_done_days"]
    tail = "" if d is None else f" (last done {d} day{'s' if d != 1 else ''} ago)"
    return f"🏋 Next up: {n['name']}{tail}"


def proposal_lines(svc: WorkoutService, summary: dict[str, Any], lang: str = "en") -> list[str]:
    """One line per server proposal not yet applied: "Bench press: 3×8 · 62.5 kg (all sets done)"."""
    from .service import describe_sets

    out = []
    for p in summary.get("proposals") or []:
        if p.get("applied"):
            continue
        sets = _as_sets(_working(p["next"]))
        name = p["name_de" if lang == "de" else "name"]
        out.append(f"{name}: {describe_sets(sets, svc.unit)} ({p.get('reason', '')})")
    return out
