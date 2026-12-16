"""Workout logic over the store: exercise lookup, logging (text or structured), PRs, last time, progression,
weeks, templates, prefs. Registered as the feature service "workouts" (other features may call
`count_between`). One instance = one person's data; nothing here reads another instance."""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any

from ..core import events as core_events
from .chatplan import fill_plan
from .events import FINISHED, STARTED, WorkoutEvent
from .library import EQUIPMENT, KINDS, MUSCLES, allows_incline, is_cardio, norm
from .parse import SetIn, parse
from .plan import normalize_items, upgrade_items
from .progression import Done, Planned, Rule, propose
from .stats import (
    RANGES,
    e1rm,
    session_points,
    since_for,
    volume,
    walk,
    week_start,
    weeks,
)
from .store import Exercise, SetRow, Template, Workout, WorkoutStore

log = logging.getLogger(__name__)


class StaleTemplate(Exception):
    """An edit based on an older revision than the stored one (HTTP 409 with the current document)."""

    def __init__(self, template: dict[str, Any]) -> None:
        super().__init__("template changed elsewhere")
        self.template = template


UNITS = ("kg", "lb")
LB = 0.45359237
OnFinish = Callable[[dict[str, Any]], Awaitable[None]]


@dataclass
class Logged:
    """What one log call saved."""

    workout: Workout
    exercise: Exercise
    sets: list[SetRow]
    prs: dict[int, list[str]] = field(default_factory=dict)
    started: bool = False
    """True when this call opened a new workout."""


def fmt_kg(kg: float | None, unit: str = "kg") -> str:
    if kg is None:
        return ""
    v = kg / LB if unit == "lb" else kg
    r = round(v * 4) / 4 if unit == "kg" else round(v)
    return f"{r:g} {unit}"


def _dur(secs: int, long: bool) -> str:
    if long and secs >= 120:
        m, r = divmod(secs, 60)
        return f"{m} min" if not r else f"{m}:{r:02d} min"
    return f"{secs} s"


def cardio_extras(s: SetRow | SetIn) -> str:
    """ " · 11 km/h · 5 % incline · level 4" for the cardio fields a set carries ("" when none)."""
    out = []
    if s.speed_kmh:
        out.append(f"{s.speed_kmh:g} km/h")
    if s.incline_pct is not None:
        out.append(f"{s.incline_pct:g} % incline")
    if s.level:
        out.append(f"level {s.level:g}")
    return "".join(f" · {x}" for x in out)


def describe_sets(sets: list[SetRow] | list[SetIn], unit: str = "kg") -> str:
    """ "3×8 · 60 kg", or "8, 8, 6 reps · 60 kg", "3×60 s", "2000 m", "3×10" (bodyweight);
    cardio: "30 min · 5 km · 11 km/h · 5 % incline"."""
    if not sets:
        return ""
    groups: list[tuple[tuple, int]] = []
    for s in sets:
        key = (s.weight_kg, s.reps, s.seconds, s.metres, s.warmup, cardio_extras(s))
        if groups and groups[-1][0] == key:
            groups[-1] = (key, groups[-1][1] + 1)
        else:
            groups.append((key, 1))
    parts = []
    for (w, reps, secs, metres, warm, extra), n in groups:
        if extra and not reps and (secs or metres):
            amount = " · ".join(
                x
                for x in (
                    _dur(secs, True) if secs else "",
                    f"{metres / 1000:g} km"
                    if metres and metres >= 1000
                    else f"{metres:g} m"
                    if metres
                    else "",
                )
                if x
            )
        else:
            amount = f"{reps}" if reps else f"{secs} s" if secs else f"{metres:g} m" if metres else "?"
        if not (reps or secs or metres) and extra:
            amount = ""
        head = f"{n}×{amount}" if n > 1 and amount else (f"{amount} reps" if reps and not w else amount)
        txt = f"{head} · {fmt_kg(w, unit)}" if w else head
        txt += extra if amount else extra.removeprefix(" · ")
        parts.append(("W " if warm else "") + txt)
    return " + ".join(parts)


def check_cardio(ex: Exercise, sets: list[SetIn]) -> None:
    """Refuse entries that cannot be right, with a message the model can act on."""
    cardio = is_cardio(ex.key, ex.muscle)
    for s in sets:
        extras = s.speed_kmh is not None or s.incline_pct is not None or s.level is not None
        if cardio and s.weight_kg is not None:
            raise ValueError(
                f"{ex.name_en} is cardio: a weight does not apply. Incline is '5 %', speed '11 km/h', "
                "resistance as 'level 5' (e.g. 'treadmill 30 min 11 km/h incline 5%')"
            )
        if extras and not cardio:
            raise ValueError(f"speed, incline and level are only for cardio exercises, not {ex.name_en}")
        if s.incline_pct is not None and not allows_incline(ex.key, ex.muscle, ex.custom):
            raise ValueError(f"{ex.name_en} has no incline")
        if cardio and extras and not (s.seconds or s.metres):
            raise ValueError(
                f"{ex.name_en}: please give a duration or a distance too (e.g. '30 min' or '5 km')"
            )
        if s.speed_kmh and s.seconds and s.metres:
            expected = s.speed_kmh * s.seconds / 3.6
            if abs(expected - s.metres) > max(0.3 * expected, 300):
                raise ValueError(
                    f"{s.speed_kmh:g} km/h for {s.seconds // 60} min is about {expected / 1000:.1f} km, not "
                    f"{s.metres / 1000:g} km: speed, duration and distance do not fit; which one is wrong?"
                )


class WorkoutService:
    def __init__(
        self,
        store: WorkoutStore,
        *,
        unit: str = "kg",
        stale_hours: float = 4.0,
        share_partner: bool = False,
        clock: Callable[[], datetime] = datetime.now,
    ) -> None:
        self.store, self.clock, self.stale_hours = store, clock, stale_hours
        self._default_unit = unit if unit in UNITS else "kg"
        self._default_share = share_partner
        self.on_finish: list[OnFinish] = []

    # -- prefs -------------------------------------------------------------------------------------
    @property
    def unit(self) -> str:
        u = self.store.pref("unit", self._default_unit)
        return u if u in UNITS else "kg"

    @property
    def share_partner(self) -> bool:
        return self.store.pref("share_partner", "1" if self._default_share else "0") == "1"

    def prefs(self) -> dict[str, Any]:
        return {"unit": self.unit, "share_partner": self.share_partner}

    def set_prefs(self, unit: str | None = None, share_partner: bool | None = None) -> dict[str, Any]:
        if unit is not None:
            if unit not in UNITS:
                raise ValueError("unit must be kg or lb")
            self.store.set_pref("unit", unit)
        if share_partner is not None:
            self.store.set_pref("share_partner", "1" if share_partner else "0")
        return self.prefs()

    def _now(self) -> str:
        return self.clock().replace(microsecond=0, tzinfo=None).isoformat()

    # -- exercises ---------------------------------------------------------------------------------
    def find_exercise(self, text: str) -> Exercise | None:
        """Exact match on a name or alias (normalized), else None."""
        n = norm(text)
        if not n:
            return None
        amap = self.store.alias_map()
        eid = amap.get(n) or amap.get(n.replace(" ", ""))
        return self.store.exercise(eid) if eid else None

    def search_exercises(self, text: str, limit: int = 5) -> list[Exercise]:
        n = norm(text)
        if not n:
            return []
        if (e := self.find_exercise(text)) is not None:
            return [e]
        hits = []
        for e in self.store.exercises():
            keys = [norm(x) for x in (e.name_en, e.name_de, *e.aliases)]
            if any(n in k or (len(k) > 3 and k in n) for k in keys):
                hits.append(e)
        return hits[:limit]

    def exercise_or_error(self, text: str) -> Exercise:
        e = self.find_exercise(text)
        if e is not None:
            return e
        close = self.search_exercises(text)
        if len(close) == 1:
            return close[0]
        names = ", ".join(x.name_en for x in close)
        raise LookupError(
            f"unknown exercise {text!r}" + (f" (did you mean: {names}?)" if names else " (add it as custom)")
        )

    def add_exercise(
        self,
        name: str,
        kind: str = "weight",
        aliases: list[str] | None = None,
        name_de: str = "",
        muscle: str = "",
        equipment: str = "",
    ) -> Exercise:
        name = " ".join(name.split())[:60]
        if not name:
            raise ValueError("name the exercise")
        if kind not in KINDS:
            raise ValueError(f"kind must be one of {', '.join(KINDS)}")
        if muscle and muscle not in MUSCLES:
            raise ValueError(f"muscle must be one of {', '.join(MUSCLES)}")
        if equipment and equipment not in EQUIPMENT:
            raise ValueError(f"equipment must be one of {', '.join(EQUIPMENT)}")
        if (old := self.find_exercise(name)) is not None:
            return old
        key = "custom_" + (norm(name).replace(" ", "_") or "x")
        n, base = 1, key
        while any(e.key == key for e in self.store.exercises()):
            n, key = n + 1, f"{base}_{n + 1}"
        al = [a.strip() for a in (aliases or []) if a.strip()][:10]
        return self.store.add_exercise(key, name, name_de.strip() or name, kind, al, muscle, equipment)

    # -- workouts ----------------------------------------------------------------------------------
    def active(self) -> Workout | None:
        """The open workout; one idle longer than `stale_hours` is closed at its last set first."""
        now = self.clock().replace(tzinfo=None)
        out = None
        for w in self.store.open_workouts():
            last = self.store.last_set_at(w.id) or w.started_at
            if now - datetime.fromisoformat(last) > timedelta(hours=self.stale_hours):
                if self.store.sets_of(w.id):
                    self.store.finish(w.id, last)
                else:
                    self.store.delete_workout(w.id)  # an empty session left open: nothing to keep
                continue
            out = w
        return out

    def start(
        self, title: str = "", template_id: int | None = None, source: str = ""
    ) -> tuple[Workout, bool]:
        """(workout, created): the open workout when there is one, else a new one."""
        if (w := self.active()) is not None:
            return w, False
        rev = None
        if template_id is not None:
            t = self.store.template(template_id)
            if t is None:
                raise LookupError(f"no template #{template_id}")
            title, rev = title or t.name, t.rev
            self.store.used_template(template_id)
        w = self.store.start(self._now(), title.strip()[:80], template_id, source, template_rev=rev)
        self._emit_started(w)
        return w, True

    def _emit_started(self, w: Workout) -> None:
        self._emit(
            WorkoutEvent(
                STARTED, "started", w.id, w.title, w.started_at, source=w.source, template_id=w.template_id
            )
        )

    def _emit(self, event: WorkoutEvent) -> None:
        """Publish on the core bus when called inside the loop; silently skipped from plain sync code."""
        try:
            core_events.bus().publish_nowait(event)
        except RuntimeError:
            pass

    def finish(self, wid: int | None = None) -> dict[str, Any]:
        w = self.store.workout(wid) if wid is not None else self.active()
        if w is None:
            raise LookupError("no open workout")
        sets = self.store.sets_of(w.id)
        if not sets:
            self.store.delete_workout(w.id)
            raise LookupError("the workout had no sets; nothing saved")
        if w.finished_at is None:
            self.store.finish(w.id, self._now())
            self._propose(w.id)
        return self.summary(w.id)

    async def finished(self, summary: dict[str, Any]) -> None:
        """Run the finish hooks (partner summary); errors are logged, never raised."""
        props = summary.get("proposals") or []
        self._emit(
            WorkoutEvent(
                FINISHED,
                "finished",
                int(summary.get("id", 0)),
                str(summary.get("title", "")),
                str(summary.get("started_at", "")),
                str(summary.get("finished_at") or ""),
                int(summary.get("minutes", 0)),
                len(summary.get("exercises", [])),
                int(summary.get("sets", 0)),
                str(summary.get("source") or ""),
                summary.get("template_id"),
                len(props),
                sum(1 for p in props if p.get("action") == "increase"),
                sum(1 for p in props if p.get("action") == "deload"),
            )
        )
        for hook in self.on_finish:
            try:
                await hook(summary)
            except Exception:
                log.exception("workouts: a finish hook failed")

    def summary(self, wid: int) -> dict[str, Any]:
        w = self.store.workout(wid)
        if w is None:
            raise LookupError(f"no workout #{wid}")
        sets = self.store.sets_of(wid)
        prs, _ = walk(self._sets_upto(wid))
        names = {e.id: e for e in self.store.exercises()}
        groups: dict[int, list[SetRow]] = {}
        for s in sets:
            groups.setdefault(s.exercise_id, []).append(s)
        end = w.finished_at or (self.store.last_set_at(wid) or w.started_at)
        minutes = int(
            (datetime.fromisoformat(end) - datetime.fromisoformat(w.started_at)).total_seconds() // 60
        )
        proposal = self.store.proposal(wid) or {}
        return {
            **w.as_dict(),
            "proposals": proposal.get("items", []),
            "minutes": max(0, minutes),
            "sets": len([s for s in sets if not s.warmup]),
            "volume": volume(sets),
            "prs": sum(1 for s in sets if s.id in prs),
            "exercises": [
                {
                    "exercise_id": eid,
                    "name": names[eid].name_en if eid in names else "?",
                    "name_de": names[eid].name_de if eid in names else "?",
                    "key": names[eid].key if eid in names else "",
                    "kind": names[eid].kind if eid in names else "weight",
                    "sets": [{**s.as_dict(), "pr": prs.get(s.id, [])} for s in rows],
                }
                for eid, rows in groups.items()
            ],
        }

    def _sets_upto(self, wid: int) -> list[SetRow]:
        """All sets of the exercises in workout `wid`, chronological (for its PR flags)."""
        eids = {s.exercise_id for s in self.store.sets_of(wid)}
        return [s for s in self.store.all_sets() if s.exercise_id in eids]

    def list_workouts(self, limit: int = 30, before: str | None = None) -> list[dict[str, Any]]:
        out = []
        all_prs, _ = walk(self.store.all_sets())
        names = {e.id: e for e in self.store.exercises()}
        for w in self.store.workouts(limit, before):
            sets = self.store.sets_of(w.id)
            ex = list(dict.fromkeys(s.exercise_id for s in sets))
            end = w.finished_at or self.store.last_set_at(w.id) or w.started_at
            out.append(
                {
                    **w.as_dict(),
                    "exercises": [names[e].name_en for e in ex if e in names],
                    "exercises_de": [names[e].name_de for e in ex if e in names],
                    "sets": len([s for s in sets if not s.warmup]),
                    "volume": volume(sets),
                    "minutes": max(
                        0,
                        int(
                            (
                                datetime.fromisoformat(end) - datetime.fromisoformat(w.started_at)
                            ).total_seconds()
                            // 60
                        ),
                    ),
                    "pr": any(s.id in all_prs for s in sets),
                }
            )
        return out

    # -- logging -----------------------------------------------------------------------------------
    def last_sets(self, eid: int, exclude_workout: int | None = None) -> list[SetRow]:
        """The sets of the most recent other workout that had this exercise (ghost values)."""
        rows = [s for s in self.store.sets_for_exercise(eid) if s.workout_id != exclude_workout]
        if not rows:
            return []
        wid = rows[-1].workout_id
        return [s for s in rows if s.workout_id == wid]

    def resolve_sets(
        self,
        ex: Exercise,
        sets: list[SetIn],
        plus_kg: float | None,
        plus_reps: int | None,
        exclude: int | None,
    ) -> list[SetIn]:
        """Turn a relative entry ("+2.5", "+1 rep", "3x8 +10 kg") into concrete sets."""
        if sets:
            if plus_kg is not None:
                if ex.kind == "bodyweight":
                    return [SetIn(**{**vars(s), "weight_kg": plus_kg}) for s in sets]
                top = self._last_top(ex.id, exclude)
                if top is None:
                    raise LookupError(f"no earlier {ex.name_en} to add {plus_kg:g} kg to")
                return [SetIn(**{**vars(s), "weight_kg": top + plus_kg}) for s in sets]
            return sets
        last = [s for s in self.last_sets(ex.id, exclude) if not s.warmup]
        if not last:
            raise LookupError(f"no earlier {ex.name_en} to repeat")
        out = []
        for s in last:
            w = s.weight_kg
            if plus_kg is not None:
                w = (w or 0) + plus_kg
            r = s.reps + (plus_reps or 0) if s.reps else s.reps
            out.append(SetIn(w, r, s.seconds, s.metres, None, False, s.speed_kmh, s.incline_pct, s.level))
        return out

    def _last_top(self, eid: int, exclude: int | None) -> float | None:
        ws = [s.weight_kg for s in self.last_sets(eid, exclude) if s.weight_kg and not s.warmup]
        return max(ws) if ws else None

    def log_sets(
        self,
        ex: Exercise,
        sets: list[SetIn],
        *,
        workout_id: int | None = None,
        client_id: str | None = None,
        source: str = "",
        at: str | None = None,
    ) -> Logged:
        if not sets:
            raise ValueError("no sets to log")
        check_cardio(ex, sets)
        if workout_id is not None:
            w = self.store.workout(workout_id)
            if w is None:
                raise LookupError(f"no workout #{workout_id}")
            started = False
        else:
            w, started = self.start(source=source)
        saved = []
        for i, s in enumerate(sets):
            cid = f"{client_id}:{i}" if client_id and len(sets) > 1 else client_id
            saved.append(
                self.store.add_set(
                    w.id, ex.id, at or self._now(), weight_kg=s.weight_kg, reps=s.reps, seconds=s.seconds,
                    metres=s.metres, rpe=s.rpe, warmup=s.warmup, client_id=cid, speed_kmh=s.speed_kmh,
                    incline_pct=s.incline_pct, level=s.level, target_reps=s.target_reps,
                    target_weight=s.target_weight, template_id=w.template_id, template_rev=w.template_rev,
                    superset=s.superset,
                )
            )  # fmt: skip
        prs, _ = walk(self.store.sets_for_exercise(ex.id))
        return Logged(w, ex, saved, {s.id: prs[s.id] for s in saved if s.id in prs}, started)

    def log_text(
        self,
        text: str,
        exercise_id: int | None = None,
        workout_id: int | None = None,
        source: str = "",
        client_id: str | None = None,
    ) -> Logged:
        """Parse `text` ("Bankdrücken 3×8 mit 60"); `exercise_id` when the phrase comes from an exercise's
        mic (then the text may leave the exercise out)."""
        p = parse(text, self.unit)
        if p is None:
            raise ValueError(f"could not read sets from {text!r} (try '3x8 @ 60 kg')")
        if exercise_id is not None:
            ex = self.store.exercise(exercise_id)
            if ex is None:
                raise LookupError(f"no exercise #{exercise_id}")
        else:
            if not p.exercise:
                raise ValueError("which exercise?")
            ex = self.exercise_or_error(p.exercise)
        wid = workout_id if workout_id is not None else (w.id if (w := self.active()) else None)
        sets = self.resolve_sets(ex, p.sets, p.plus_kg, p.plus_reps, wid)
        sets = fill_plan(self, self.store.workout(wid) if wid is not None else None, ex, sets)
        return self.log_sets(ex, sets, workout_id=workout_id, source=source, client_id=client_id)

    def correct_last(
        self, exercise_id: int | None = None, weight_kg: float | None = None, reps: int | None = None
    ) -> SetRow:
        """Change weight/reps of the latest set of the open workout (of ``exercise_id`` when given)."""
        w = self.active()
        if w is None:
            raise LookupError("no open workout")
        rows = [s for s in self.store.sets_of(w.id) if exercise_id in (None, s.exercise_id)]
        if not rows:
            raise LookupError("no set to correct")
        if weight_kg is None and reps is None:
            raise ValueError("nothing to change (give weight and/or reps)")
        fields = {k: v for k, v in (("weight_kg", weight_kg), ("reps", reps)) if v is not None}
        out = self.store.update_set(rows[-1].id, **fields)
        assert out is not None
        return out

    def undo(self, set_ids: list[int]) -> int:
        """Delete these sets; an auto-started workout left empty goes too."""
        wids = {s.workout_id for i in set_ids if (s := self.store.set(i)) is not None}
        n = self.store.delete_sets(set_ids)
        for wid in wids:
            if not self.store.sets_of(wid):
                self.store.delete_workout(wid)
        return n

    def undo_last(self) -> str:
        sets = self.store.all_sets()
        if not sets:
            return "Nothing to undo."
        last = sets[-1]
        batch = [
            s.id
            for s in sets
            if s.workout_id == last.workout_id
            and s.exercise_id == last.exercise_id
            and s.done_at == last.done_at
        ]
        ex = self.store.exercise(last.exercise_id)
        self.undo(batch)
        return f"Removed {len(batch)} set(s) of {ex.name_en if ex else '?'}."

    # -- offline sync (the phone's local session) ---------------------------------------------------
    def sync(
        self,
        client_id: str,
        *,
        started_at: str | None,
        finished_at: str | None,
        title: str = "",
        template_id: int | None = None,
        sets: list[tuple[str, int, SetIn, str]] | None = None,
        deleted: list[str] | None = None,
        discard: bool = False,
        save_template: str = "",
    ) -> dict[str, Any]:
        """Upsert one workout the phone logged (maybe offline) by its ``client_id``; safe to repeat.

        ``sets`` = [(set client id, exercise id, values, done_at)]: the phone's sets win over the server copy;
        ``deleted`` = client ids the phone removed. Sets the server has that the phone did not create (voice,
        chat) are kept and logged. Returns the summary, the set ids and PR kinds by client id, and whether
        this call finished the workout (then the caller runs the finish hooks)."""
        w = self.store.workout_by_client(client_id)
        if discard:
            if w is not None:
                self.store.delete_workout(w.id)
            return {"deleted": True, "workout": None, "finished_now": False}
        created = w is None
        if w is None:
            tpl = self.store.template(template_id) if template_id is not None else None
            template_id = tpl.id if tpl else None
            if tpl:
                self.store.used_template(tpl.id)
            w = self.store.start(
                started_at or self._now(), title.strip()[:80], template_id, "app", client_id,
                template_rev=tpl.rev if tpl else None,
            )  # fmt: skip
            if not finished_at:  # a workout arriving already finished (offline) only gets the finished event
                self._emit_started(w)
        elif title.strip() and title.strip()[:80] != w.title:
            self.store.set_title(w.id, title.strip()[:80])
        was_open = w.finished_at is None
        ids: dict[str, int] = {}
        for cid, eid, s, at in sets or []:
            row = self.store.upsert_set(
                w.id, eid, at, cid, weight_kg=s.weight_kg, reps=s.reps, seconds=s.seconds, metres=s.metres,
                rpe=s.rpe, warmup=s.warmup, speed_kmh=s.speed_kmh, incline_pct=s.incline_pct, level=s.level,
                target_reps=s.target_reps, target_weight=s.target_weight, template_id=w.template_id,
                template_rev=w.template_rev, superset=s.superset,
            )  # fmt: skip
            ids[cid] = row.id
        self.store.delete_by_client(w.id, [d for d in deleted or [] if d not in ids])
        kept = [s for s in self.store.sets_of(w.id) if s.id not in ids.values()]
        if kept:
            log.info("workouts: sync of workout #%d kept %d set(s) the phone did not send", w.id, len(kept))
        finished_now = False
        if finished_at and was_open:
            if not self.store.sets_of(w.id):
                self.store.delete_workout(w.id)
                return {"deleted": True, "empty": True, "workout": None, "finished_now": False}
            self.store.finish(w.id, finished_at)
            self._propose(w.id)
            finished_now = True
        template = None
        name = " ".join(save_template.split())[:60]
        if name and self.store.sets_of(w.id) and not any(t.name == name for t in self.store.templates()):
            template = self.save_template(w.id, name).as_dict()
        summary = self.summary(w.id)
        by_id = {v: k for k, v in ids.items()}
        prs = {
            by_id[s["id"]]: s["pr"]
            for b in summary["exercises"]
            for s in b["sets"]
            if s["id"] in by_id and s["pr"]
        }
        return {
            "workout": summary,
            "created": created,
            "finished_now": finished_now,
            "set_ids": ids,
            "prs": prs,
            "kept": len(kept),
            "template": template,
        }

    def offline_pack(self, exclude_workout: int | None = None) -> dict[str, Any]:
        """What the phone caches to log without a connection: the library, templates, last time's sets and
        the all-time records (for the local PR badge) of every exercise with history."""
        sets = [s for s in self.store.all_sets() if s.workout_id != exclude_workout]
        _, bests = walk(sets)
        last_wid: dict[int, int] = {}
        for s in sets:
            last_wid[s.exercise_id] = s.workout_id
        last: dict[str, list[dict[str, Any]]] = {}
        for s in sets:
            if last_wid.get(s.exercise_id) == s.workout_id:
                last.setdefault(str(s.exercise_id), []).append(s.as_dict())
        return {
            **self.prefs(),
            "exercises": [e.as_dict() for e in self.store.exercises()],
            "templates": self.templates(),
            "last": last,
            "records": {
                str(eid): {**r.as_dict(), "reps_at": [[w, n] for w, n in sorted(r.reps_at.items())]}
                for eid, r in bests.items()
            },
        }

    # -- questions ---------------------------------------------------------------------------------
    def last_text(self, ex: Exercise, lang: str = "en") -> str:
        sets = self.last_sets(ex.id)
        if not sets:
            return f"No {ex.name(lang)} logged yet."
        day = sets[0].done_at[:10]
        return f"{ex.name(lang)} on {day}: {describe_sets(sets, self.unit)}."

    def history(self, eid: int, range_: str = "3m") -> dict[str, Any]:
        """Per-session points of one exercise in the range, PR flags, all-time records."""
        ex = self.store.exercise(eid)
        if ex is None:
            raise LookupError(f"no exercise #{eid}")
        all_sets = self.store.sets_for_exercise(eid)
        prs, bests = walk(all_sets)
        since = since_for(range_, self.clock().date())
        rows = [s for s in all_sets if since is None or s.done_at[:10] >= since.isoformat()]
        points = session_points(rows, prs)
        sessions = []
        by: dict[int, list[SetRow]] = {}
        for s in rows:
            by.setdefault(s.workout_id, []).append(s)
        for p in reversed(points):
            sessions.append(
                {**p, "rows": [{**s.as_dict(), "pr": prs.get(s.id, [])} for s in by[p["workout_id"]]]}
            )
        rec = bests.get(eid)
        return {
            "exercise": ex.as_dict(),
            "range": range_ if range_ in RANGES else "3m",
            "points": points,
            "sessions": sessions,
            "records": rec.as_dict() if rec else {},
        }

    def progress_text(self, ex: Exercise, range_: str = "3m", lang: str = "en") -> str:
        h = self.history(ex.id, range_)
        pts = h["points"]
        if not pts:
            return f"No {ex.name(lang)} in that period."
        first, last = pts[0], pts[-1]
        bits = [f"{len(pts)} sessions since {first['date']}"]
        if first["e1rm"] and last["e1rm"]:
            bits.append(f"est. 1RM {first['e1rm']:g} → {last['e1rm']:g} kg")
        if first["top_weight"] and last["top_weight"]:
            bits.append(
                f"top set {fmt_kg(first['top_weight'], self.unit)} → {fmt_kg(last['top_weight'], self.unit)}"
            )
        elif first["best_reps"] and last["best_reps"]:
            bits.append(f"best reps {first['best_reps']} → {last['best_reps']}")
        prs = sum(1 for p in pts if p["pr"])
        if prs:
            bits.append(f"{prs} session(s) with a PR")
        rec = h["records"]
        if rec.get("weight_kg"):
            bits.append(f"heaviest ever {fmt_kg(rec['weight_kg'], self.unit)}")
        return f"{ex.name(lang)}: " + "; ".join(bits) + "."

    def count_between(self, start: date | datetime, end: date | datetime) -> int:
        """Finished workouts that started in the range (local time). Datetimes: [start, end); dates
        (health_weekly's weekly card): whole days, both ends included. Aware datetimes are made naive."""

        def at(d: date | datetime, end: bool) -> str:
            if isinstance(d, datetime):
                return d.replace(tzinfo=None).isoformat()
            return (d + timedelta(days=1 if end else 0)).isoformat()

        a, b = at(start, False), at(end, True)
        return sum(1 for w in self.store.workouts(100000, before=b, since=a) if w.finished_at)

    def week(self, day: date | None = None) -> dict[str, Any]:
        """The week (Mon–Sun) containing `day`: sessions, working sets, volume, PRs as text lines."""
        day = day or self.clock().date()
        start = week_start(day)
        end = start + timedelta(days=7)
        all_sets = self.store.all_sets()
        with_sets = {s.workout_id for s in all_sets}
        ws = [
            w
            for w in self.store.workouts(1000, before=end.isoformat(), since=start.isoformat())
            if w.id in with_sets  # an empty open workout is not a session
        ]
        ids = {w.id for w in ws}
        prs, _ = walk(all_sets)
        names = {e.id: e for e in self.store.exercises()}
        week_sets = [s for s in all_sets if s.workout_id in ids]
        pr_lines: list[str] = []
        best_per_ex: dict[int, SetRow] = {}
        for s in week_sets:
            if s.id in prs and s.weight_kg:
                cur = best_per_ex.get(s.exercise_id)
                if cur is None or (e1rm(s.weight_kg, s.reps) or 0) > (e1rm(cur.weight_kg, cur.reps) or 0):
                    best_per_ex[s.exercise_id] = s
            elif s.id in prs and s.exercise_id not in best_per_ex:
                best_per_ex[s.exercise_id] = s
        for eid, s in best_per_ex.items():
            n = names[eid].name_en if eid in names else "?"
            what = (
                f"{fmt_kg(s.weight_kg, self.unit)} × {s.reps}"
                if s.weight_kg and s.reps
                else describe_sets([s], self.unit)
            )
            pr_lines.append(f"{n} {what}")
        return {
            "week": start.isoformat(),
            "sessions": len(ws),
            "sets": len([s for s in week_sets if not s.warmup]),
            "volume": volume(week_sets),
            "prs": pr_lines,
        }

    def week_line(self, day: date | None = None) -> str | None:
        """ "3 sessions · 52 sets · 9.8 t · PR: Squat 100 kg × 5" (calm: no streaks); None = empty week."""
        w = self.week(day)
        if not w["sessions"]:
            return None
        vol = w["volume"]
        vtxt = (
            (f"{round(vol / 1000, 1):g} t" if vol >= 1000 else f"{vol:g} kg")
            if self.unit == "kg"
            else f"{vol / LB:,.0f} lb"
        )
        parts = [f"{w['sessions']} session{'s' if w['sessions'] != 1 else ''}", f"{w['sets']} sets"]
        if vol:
            parts.append(vtxt)
        line = "🏋 Training: " + " · ".join(parts)
        if w["prs"]:
            line += " · PR: " + ", ".join(w["prs"][:3])
        return line

    def weeks(self, range_: str = "3m") -> list[dict[str, Any]]:
        today = self.clock().date()
        days = RANGES.get(range_, RANGES["3m"])
        n = None if days is None else max(1, days // 7)
        since = None if n is None else week_start(today - timedelta(weeks=n - 1)).isoformat()
        sets = self.store.all_sets(since)
        with_sets = {s.workout_id for s in sets}
        ws = [w for w in self.store.workouts(100000, since=since) if w.id in with_sets]
        return weeks([(w.id, w.started_at) for w in ws], sets, today, n)

    # -- templates ---------------------------------------------------------------------------------
    def save_template(self, wid: int, name: str = "") -> Template:
        w = self.store.workout(wid)
        if w is None:
            raise LookupError(f"no workout #{wid}")
        sets = self.store.sets_of(wid)
        if not sets:
            raise ValueError("the workout has no sets")
        items: dict[int, dict[str, Any]] = {}
        for s in sets:
            if s.warmup:
                continue
            it = items.setdefault(s.exercise_id, {"exercise_id": s.exercise_id, "sets": []})
            it["sets"].append(
                {"weight_kg": s.weight_kg, "reps": s.reps, "seconds": s.seconds, "metres": s.metres}
            )
            if s.superset:
                it["superset"] = s.superset
        name = " ".join((name or w.title or f"Workout {w.started_at[:10]}").split())[:60]
        return self.store.add_template(name, upgrade_items(list(items.values())), self._now())

    def _known(self) -> set[int]:
        return {e.id for e in self.store.exercises()}

    def create_template(
        self, name: str, items: Any = None, note: str = "", client_id: str | None = None
    ) -> tuple[Template, bool]:
        """A type from scratch (``items`` = v2 docs, see plan.py). (template, created); a replay with the same
        ``client_id`` answers the first one (created False)."""
        if client_id and (old := self.store.template_by_client(client_id)) is not None:
            return old, False
        name = " ".join(name.split())[:60]
        if not name:
            raise ValueError("name it")
        docs = normalize_items(items or [], self._known())
        return self.store.add_template(name, docs, self._now(), _note(note), client_id), True

    def edit_template(
        self,
        tid: int,
        rev: int | None = None,
        *,
        name: str | None = None,
        items: Any = None,
        note: str | None = None,
        archived: bool | None = None,
    ) -> Template:
        """Edit with revision: ``rev`` is the revision the client based its edit on. An older one is refused
        (StaleTemplate carries the current document) unless the edit changes nothing (a replay)."""
        t = self.store.template(tid)
        if t is None:
            raise LookupError(f"no template #{tid}")
        new_name = None if name is None else " ".join(name.split())[:60]
        if new_name == "":
            raise ValueError("name it")
        docs = None if items is None else normalize_items(items, self._known())
        new_note = None if note is None else _note(note)
        same = (
            (new_name is None or new_name == t.name)
            and (docs is None or docs == t.items)
            and (new_note is None or new_note == t.note)
            and (archived is None or archived == t.archived)
        )
        if same:
            return t
        if rev is not None and rev < t.rev:
            raise StaleTemplate(self.template_dict(t))
        out = self.store.update_template(
            tid, self._now(), name=new_name, items=docs, note=new_note, archived=archived
        )
        assert out is not None
        return out

    def reorder_template(self, tid: int, exercise_ids: list[int], rev: int | None = None) -> Template:
        """New exercise order: ``exercise_ids`` must name exactly the template's exercises."""
        t = self.store.template(tid)
        if t is None:
            raise LookupError(f"no template #{tid}")
        pool = list(t.items)
        out = []
        for eid in exercise_ids:
            hit = next((i for i, it in enumerate(pool) if it["exercise_id"] == eid), None)
            if hit is None:
                raise ValueError("exercise_ids must match the template's exercises")
            out.append(pool.pop(hit))
        if pool:
            raise ValueError("exercise_ids must match the template's exercises")
        return self.edit_template(tid, rev, items=out)

    def remove_template(self, tid: int, archive: bool = False) -> bool:
        if archive:
            return self.store.template(tid) is not None and self.edit_template(tid, archived=True) is not None
        return self.store.delete_template(tid)

    def edit_template_exercise(
        self,
        tid: int,
        eid: int,
        *,
        sets: Any = None,
        rule: Any = None,
        note: str | None = None,
    ) -> Template:
        """Change one exercise of a type (added at the end when missing): planned sets, rule and/or note."""
        t = self.store.template(tid)
        if t is None:
            raise LookupError(f"no template #{tid}")
        items = [dict(i) for i in t.items]
        item = next((i for i in items if i["exercise_id"] == eid), None)
        if item is None:
            item = {"exercise_id": eid}
            items.append(item)
        if sets is not None:
            item["sets"] = sets
        if rule is not None:
            item["rule"] = rule
        if note is not None:
            item["note"] = note
        return self.edit_template(tid, items=items)

    def previous_for_template(
        self, tid: int, exclude: int | None = None
    ) -> tuple[Workout | None, dict[int, list[SetRow]]]:
        """'Previous = same type': the last finished session of template ``tid`` and its sets by exercise."""
        w = self.store.last_workout_of_template(tid, exclude)
        if w is None:
            return None, {}
        by: dict[int, list[SetRow]] = {}
        for s in self.store.sets_of(w.id):
            by.setdefault(s.exercise_id, []).append(s)
        return w, by

    def template_dict(self, t: Template, history: bool = False, exclude: int | None = None) -> dict[str, Any]:
        names = {e.id: e for e in self.store.exercises()}
        last, previous = self.previous_for_template(t.id, exclude)
        return {
            **t.as_dict(history),
            "exercises": [names[i["exercise_id"]].name_en for i in t.items if i["exercise_id"] in names],
            "exercises_de": [names[i["exercise_id"]].name_de for i in t.items if i["exercise_id"] in names],
            "last_done": last.started_at if last else None,
            "last_workout_id": last.id if last else None,
            "previous": {str(e): [s.as_dict() for s in rows] for e, rows in previous.items()},
        }

    def templates(self, archived: bool = False) -> list[dict[str, Any]]:
        return [self.template_dict(t) for t in self.store.templates(archived)]

    def find_template(self, name: str) -> Template | None:
        n = norm(name)
        for t in self.store.templates():
            if norm(t.name) == n or (n and n in norm(t.name)):
                return t
        return None

    def start_plan(self, w: Workout) -> list[dict[str, Any]]:
        """What the app shows for a workout started from a type: per exercise its plan (sets, rule, note,
        superset), ``last`` (the exercise's most recent other session) and ``previous`` (same type)."""
        t = self.store.template(w.template_id) if w.template_id is not None else None
        if t is None:
            return []
        _, previous = self.previous_for_template(t.id, w.id)
        plan = []
        for item in t.items:
            eid = int(item["exercise_id"])
            if (ex := self.store.exercise(eid)) is None:
                continue
            plan.append(
                {
                    **item,
                    "exercise": ex.as_dict(),
                    "last": [s.as_dict() for s in self.last_sets(eid, w.id)],
                    "previous": [s.as_dict() for s in previous.get(eid, [])],
                }
            )
        return plan

    # -- progression: proposals at finish, applied with one tap --------------------------------------
    def _propose(self, wid: int) -> None:
        """Compute the next targets of the finished workout's template and store them with the workout."""
        w = self.store.workout(wid)
        t = self.store.template(w.template_id) if w and w.template_id is not None else None
        if w is None or t is None:
            return
        sets = self.store.sets_of(wid)
        out: list[dict[str, Any]] = []
        seen: set[int] = set()
        for item in t.items:
            eid = int(item["exercise_id"])
            ex = self.store.exercise(eid)
            if ex is None or eid in seen:
                continue
            seen.add(eid)
            rows = item["sets"]
            idx = [i for i, r in enumerate(rows) if (r.get("type") or "working") == "working"]
            rule = Rule.from_dict(item["rule"])
            done = [
                Done(s.reps, s.weight_kg, s.target_reps)
                for s in sets
                if s.exercise_id == eid and not s.warmup
            ]
            res = propose(ex.kind, rule, [Planned.from_dict(rows[i]) for i in idx], done)
            if res.action in ("none", "skipped", "hold"):
                continue
            nxt = [dict(r) for r in rows]
            for i, p in zip(idx, res.sets, strict=True):
                nxt[i] = {**rows[i], **p.as_dict()}
            out.append(
                {
                    "exercise_id": eid, "name": ex.name_en, "name_de": ex.name_de, "rule": rule.kind,
                    "action": res.action, "reason": res.reason, "fails": res.fails,
                    "current": rows, "next": nxt, "applied": False,
                }
            )  # fmt: skip
        self.store.set_proposal(wid, {"template_id": t.id, "base_rev": t.rev, "items": out})

    def apply_proposals(self, wid: int, exercise_ids: list[int] | None = None) -> dict[str, Any]:
        """Write the ticked proposals of workout ``wid`` into its template as the new targets (revision + 1).
        ``exercise_ids`` None = all not yet applied; applying twice changes nothing."""
        doc = self.store.proposal(wid)
        if not doc:
            raise LookupError("no proposals for this workout")
        t = self.store.template(int(doc["template_id"]))
        if t is None:
            raise LookupError("the template no longer exists")
        items = [dict(i) for i in t.items]
        applied: list[int] = []
        for e in doc["items"]:
            if e.get("applied") or (exercise_ids is not None and e["exercise_id"] not in exercise_ids):
                continue
            item = next((i for i in items if i["exercise_id"] == e["exercise_id"]), None)
            if item is None:
                continue
            item["sets"] = e["next"]
            if e["rule"] != "none":
                item["rule"] = {**item["rule"], "fails": e["fails"]}
            e["applied"] = True
            applied.append(e["exercise_id"])
        if applied:
            out = self.store.update_template(t.id, self._now(), items=items)
            assert out is not None
            t = out
            self.store.set_proposal(wid, doc)
        return {"applied": applied, "template": self.template_dict(t)}


def _note(v: Any) -> str:
    return " ".join(str(v or "").split())[:300]
