"""Phone API under /api/v1/workouts (docs/app-api.md "Workouts"). Every route answers from this instance's
own workouts.db only; there is no parameter that names another instance."""

from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request

from ..core.feature import ApiDeps
from .library import KINDS
from .parse import SetIn
from .service import WorkoutService
from .stats import RANGES

MAX_CLIENT_ID = 64


def _num(v: Any, name: str, lo: float, hi: float, integer: bool = False) -> Any:
    if v is None or v == "":
        return None
    try:
        x = int(v) if integer else float(v)
    except (TypeError, ValueError) as e:
        raise ValueError(f"{name} must be a number") from e
    if integer and isinstance(v, float) and v != int(v):
        raise ValueError(f"{name} must be a whole number")
    if not lo <= x <= hi:
        raise ValueError(f"{name} out of range")
    return x


def set_in(d: dict[str, Any]) -> SetIn:
    s = SetIn(
        weight_kg=_num(d.get("weight_kg"), "weight_kg", 0, 1000),
        reps=_num(d.get("reps"), "reps", 0, 1000, True),
        seconds=_num(d.get("seconds"), "seconds", 0, 86400, True),
        metres=_num(d.get("metres"), "metres", 0, 1_000_000),
        rpe=_num(d.get("rpe"), "rpe", 1, 10),
        warmup=bool(d.get("warmup", False)),
    )
    if not (s.reps or s.seconds or s.metres):
        raise ValueError("a set needs reps, seconds or metres")
    return s


def _at(v: Any) -> str | None:
    """Optional done_at from the phone's offline queue (ISO, local) -> naive local ISO."""
    if not v:
        return None
    try:
        return datetime.fromisoformat(str(v)).replace(tzinfo=None, microsecond=0).isoformat()
    except ValueError as e:
        raise ValueError("done_at must be ISO date-time") from e


def logged_payload(svc: WorkoutService, logged: Any) -> dict[str, Any]:
    return {
        "workout_id": logged.workout.id,
        "exercise": logged.exercise.as_dict(),
        "sets": [{**s.as_dict(), "pr": logged.prs.get(s.id, [])} for s in logged.sets],
        "started": logged.started,
    }


def register(router: APIRouter, deps: ApiDeps, svc: WorkoutService, rest_seconds: int = 120) -> None:  # noqa: C901
    from ..app_api.api import SMALL_BODY, read_json

    Authed = Annotated[Any, Depends(deps.auth)]

    def guarded(fn: Any) -> Any:
        try:
            return fn()
        except LookupError as e:
            raise HTTPException(404, str(e)) from e
        except ValueError as e:
            raise HTTPException(400, str(e)) from e

    def rng(r: str) -> str:
        if r not in RANGES:
            raise HTTPException(400, f"range must be one of {', '.join(RANGES)}")
        return r

    @router.get("/workouts/state")
    async def wo_state(device: Authed) -> dict[str, Any]:
        """Prefs, the open workout (or null), this week and the templates: the Training section."""
        w = svc.active()
        return {
            **svc.prefs(),
            "rest_seconds": rest_seconds,
            "active": svc.summary(w.id) if w else None,
            "week": svc.week(),
            "week_line": svc.week_line(),
            "templates": svc.templates(),
        }

    @router.put("/workouts/prefs")
    async def wo_prefs(request: Request, device: Authed) -> dict[str, Any]:
        d = await read_json(request, SMALL_BODY)
        share = d.get("share_partner")
        return guarded(lambda: svc.set_prefs(d.get("unit"), None if share is None else bool(share)))

    @router.get("/workouts/exercises")
    async def wo_exercises(device: Authed) -> dict[str, Any]:
        return {"exercises": [e.as_dict() for e in svc.store.exercises()]}

    @router.post("/workouts/exercises")
    async def wo_exercise_add(request: Request, device: Authed) -> dict[str, Any]:
        d = await read_json(request, SMALL_BODY)
        kind = str(d.get("kind") or "weight")
        if kind not in KINDS:
            raise HTTPException(400, f"kind must be one of {', '.join(KINDS)}")
        aliases = d.get("aliases") or []
        if not isinstance(aliases, list):
            raise HTTPException(400, "aliases must be a list")
        return guarded(
            lambda: svc.add_exercise(
                str(d.get("name", "")), kind, [str(a) for a in aliases], str(d.get("name_de", ""))
            ).as_dict()
        )

    @router.get("/workouts/exercises/{eid:int}/last")
    async def wo_last(eid: int, device: Authed, exclude: int | None = None) -> dict[str, Any]:
        """Ghost values: the sets of the last other workout with this exercise."""
        if svc.store.exercise(eid) is None:
            raise HTTPException(404, "no such exercise")
        sets = svc.last_sets(eid, exclude)
        return {"sets": [s.as_dict() for s in sets], "date": sets[0].done_at[:10] if sets else None}

    @router.get("/workouts/exercises/{eid:int}/history")
    async def wo_history(eid: int, device: Authed, range: str = "3m") -> dict[str, Any]:  # noqa: A002
        return guarded(lambda: svc.history(eid, rng(range)))

    @router.get("/workouts/weeks")
    async def wo_weeks(device: Authed, range: str = "3m") -> dict[str, Any]:  # noqa: A002
        return {"weeks": svc.weeks(rng(range))}

    @router.get("/workouts/list")
    async def wo_list(device: Authed, limit: int = 30, before: str = "") -> dict[str, Any]:
        return {"workouts": svc.list_workouts(max(1, min(limit, 200)), before or None)}

    @router.post("/workouts/start")
    async def wo_start(request: Request, device: Authed) -> dict[str, Any]:
        d = await read_json(request, SMALL_BODY)
        tid = d.get("template_id")

        def go() -> dict[str, Any]:
            w, created = svc.start(str(d.get("title", "")), int(tid) if tid is not None else None, "app")
            plan = []
            if created and w.template_id is not None and (t := svc.store.template(w.template_id)):
                for item in t.items:
                    eid = int(item["exercise_id"])
                    if (ex := svc.store.exercise(eid)) is None:
                        continue
                    plan.append(
                        {
                            "exercise": ex.as_dict(),
                            "sets": item.get("sets", []),
                            "last": [s.as_dict() for s in svc.last_sets(eid, w.id)],
                        }
                    )
            return {"workout": svc.summary(w.id), "created": created, "plan": plan}

        return guarded(go)

    @router.get("/workouts/{wid:int}")
    async def wo_get(wid: int, device: Authed) -> dict[str, Any]:
        return guarded(lambda: svc.summary(wid))

    @router.delete("/workouts/{wid:int}")
    async def wo_delete(wid: int, device: Authed) -> dict[str, Any]:
        if not svc.store.delete_workout(wid):
            raise HTTPException(404, "no such workout")
        return {"ok": True}

    @router.post("/workouts/{wid:int}/sets")
    async def wo_add_set(wid: int, request: Request, device: Authed) -> dict[str, Any]:
        d = await read_json(request, SMALL_BODY)
        cid = d.get("client_id")
        if cid is not None and (not isinstance(cid, str) or len(cid) > MAX_CLIENT_ID):
            raise HTTPException(400, "bad client_id")

        def go() -> dict[str, Any]:
            ex = svc.store.exercise(int(d.get("exercise_id", 0)))
            if ex is None:
                raise LookupError("no such exercise")
            logged = svc.log_sets(ex, [set_in(d)], workout_id=wid, client_id=cid, at=_at(d.get("done_at")))
            return logged_payload(svc, logged)

        return guarded(go)

    @router.post("/workouts/{wid:int}/log")
    async def wo_log(wid: int, request: Request, device: Authed) -> dict[str, Any]:
        """A spoken or typed phrase ("3x8 mit 60") for this workout; `exercise_id` from the exercise's mic."""
        d = await read_json(request, SMALL_BODY)
        eid = d.get("exercise_id")
        return guarded(
            lambda: logged_payload(
                svc,
                svc.log_text(
                    str(d.get("text", ""))[:200], int(eid) if eid is not None else None, wid, "voice"
                ),
            )
        )

    @router.patch("/workouts/sets/{sid:int}")
    async def wo_edit_set(sid: int, request: Request, device: Authed) -> dict[str, Any]:
        d = await read_json(request, SMALL_BODY)

        def go() -> dict[str, Any]:
            if svc.store.set(sid) is None:
                raise LookupError("no such set")
            fields: dict[str, Any] = {}
            for k, lo, hi, integer in (
                ("weight_kg", 0, 1000, False), ("reps", 0, 1000, True), ("seconds", 0, 86400, True),
                ("metres", 0, 1_000_000, False), ("rpe", 1, 10, False),
            ):  # fmt: skip
                if k in d:
                    fields[k] = _num(d[k], k, lo, hi, integer)
            if "warmup" in d:
                fields["warmup"] = bool(d["warmup"])
            s = svc.store.update_set(sid, **fields)
            assert s is not None
            return s.as_dict()

        return guarded(go)

    @router.delete("/workouts/sets/{sid:int}")
    async def wo_delete_set(sid: int, device: Authed) -> dict[str, Any]:
        if svc.store.set(sid) is None:
            raise HTTPException(404, "no such set")
        svc.store.delete_sets([sid])
        return {"ok": True}

    @router.post("/workouts/{wid:int}/finish")
    async def wo_finish(wid: int, device: Authed) -> dict[str, Any]:
        summary = guarded(lambda: svc.finish(wid))
        await svc.finished(summary)
        return summary

    @router.get("/workouts/templates")
    async def wo_templates(device: Authed) -> dict[str, Any]:
        return {"templates": svc.templates()}

    @router.post("/workouts/templates")
    async def wo_template_add(request: Request, device: Authed) -> dict[str, Any]:
        d = await read_json(request, SMALL_BODY)
        return guarded(
            lambda: svc.save_template(int(d.get("workout_id", 0)), str(d.get("name", ""))).as_dict()
        )

    @router.patch("/workouts/templates/{tid:int}")
    async def wo_template_rename(tid: int, request: Request, device: Authed) -> dict[str, Any]:
        d = await read_json(request, SMALL_BODY)
        name = " ".join(str(d.get("name", "")).split())[:60]
        if not name:
            raise HTTPException(400, "name it")
        if not svc.store.rename_template(tid, name):
            raise HTTPException(404, "no such template")
        return {"ok": True}

    @router.delete("/workouts/templates/{tid:int}")
    async def wo_template_delete(tid: int, device: Authed) -> dict[str, Any]:
        if not svc.store.delete_template(tid):
            raise HTTPException(404, "no such template")
        return {"ok": True}
