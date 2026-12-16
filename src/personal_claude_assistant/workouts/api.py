"""Phone API under /api/v1/workouts (docs/app-api.md "Workouts"). Every route answers from this instance's
own workouts.db only; there is no parameter that names another instance."""

from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request

from ..app_api.dedupe import ClientIds
from ..core.feature import ApiDeps
from .library import EQUIPMENT, KINDS, MUSCLES
from .parse import SetIn
from .service import StaleTemplate, WorkoutService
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


def _id(v: Any, name: str) -> int | None:
    """An optional row id from a request body; ValueError (a 400) for anything but a whole number."""
    if isinstance(v, bool | list | dict):
        raise ValueError(f"{name} must be a number")
    return _num(v, name, 0, 2**62, True)


def _superset(v: Any) -> str | None:
    if v in (None, ""):
        return None
    if isinstance(v, bool | list | dict) or len(str(v)) > 16:
        raise ValueError("superset must be a short id")
    return str(v)


def set_in(d: dict[str, Any]) -> SetIn:
    s = SetIn(
        weight_kg=_num(d.get("weight_kg"), "weight_kg", 0, 1000),
        reps=_num(d.get("reps"), "reps", 0, 1000, True),
        seconds=_num(d.get("seconds"), "seconds", 0, 86400, True),
        metres=_num(d.get("metres"), "metres", 0, 1_000_000),
        rpe=_num(d.get("rpe"), "rpe", 1, 10),
        warmup=bool(d.get("warmup", False)),
        speed_kmh=_num(d.get("speed_kmh"), "speed_kmh", 0, 100),
        incline_pct=_num(d.get("incline_pct"), "incline_pct", -10, 40),
        level=_num(d.get("level"), "level", 0, 100),
        target_reps=_num(d.get("target_reps"), "target_reps", 0, 1000, True),
        target_weight=_num(d.get("target_weight"), "target_weight", 0, 1000),
        superset=_superset(d.get("superset")),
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


def _cid(v: Any) -> str | None:
    if v is None:
        return None
    if not isinstance(v, str) or not v.strip() or len(v) > MAX_CLIENT_ID:
        raise HTTPException(400, "bad client_id")
    return v


MAX_SYNC_SETS = 300


def sync_call(svc: WorkoutService, d: dict[str, Any]) -> dict[str, Any]:
    """`POST /workouts/sync` body -> `svc.sync`. A set the server cannot take (unknown exercise, no amount)
    is skipped and named in `skipped`, so one bad row never loses the whole workout."""
    cid = _cid(d.get("client_id"))
    if cid is None:
        raise ValueError("client_id required")
    raw = d.get("sets") or []
    if not isinstance(raw, list) or len(raw) > MAX_SYNC_SETS:
        raise ValueError("sets must be a list")
    known = {e.id for e in svc.store.exercises()}
    sets: list[tuple[str, int, SetIn, str]] = []
    skipped: list[str] = []
    for r in raw:
        if not isinstance(r, dict):
            continue
        scid = _cid(r.get("client_id"))
        if scid is None:
            continue
        try:
            eid = int(r.get("exercise_id", 0))
            if eid not in known and isinstance(r.get("exercise"), dict):
                eid = _offline_exercise(svc, r["exercise"])  # custom exercise made offline: created by name
                known.add(eid)
            if eid not in known:
                raise ValueError("unknown exercise")
            sets.append(
                (
                    scid,
                    eid,
                    set_in(r),
                    _at(r.get("done_at")) or svc.clock().replace(microsecond=0, tzinfo=None).isoformat(),
                )
            )
        except (TypeError, ValueError):
            skipped.append(scid)
    deleted = [x for x in d.get("deleted") or [] if isinstance(x, str) and 0 < len(x) <= MAX_CLIENT_ID]
    tid = d.get("template_id")
    out = svc.sync(
        cid,
        started_at=_at(d.get("started_at")),
        finished_at=_at(d.get("finished_at")),
        title=str(d.get("title") or ""),
        template_id=_id(tid, "template_id"),
        sets=sets,
        deleted=deleted,
        discard=bool(d.get("discard", False)),
        save_template=str(d.get("save_template") or ""),
    )
    return {**out, "skipped": skipped}


def _offline_exercise(svc: WorkoutService, d: dict[str, Any]) -> int:
    """`{name, kind?}` of an exercise made offline -> its id (the existing one when the name matches)."""
    kind = str(d.get("kind") or "weight")
    muscle, equipment = str(d.get("muscle") or ""), str(d.get("equipment") or "")
    return svc.add_exercise(
        str(d.get("name", "")),
        kind if kind in KINDS else "weight",
        muscle=muscle if muscle in MUSCLES else "",
        equipment=equipment if equipment in EQUIPMENT else "",
    ).id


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
    seen = ClientIds(getattr(svc.store, "_db", None))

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
        cid = _cid(d.get("client_id"))
        kind = str(d.get("kind") or "weight")
        if kind not in KINDS:
            raise HTTPException(400, f"kind must be one of {', '.join(KINDS)}")
        muscle, equipment = str(d.get("muscle") or ""), str(d.get("equipment") or "")
        if muscle and muscle not in MUSCLES:
            raise HTTPException(400, f"muscle must be one of {', '.join(MUSCLES)}")
        if equipment and equipment not in EQUIPMENT:
            raise HTTPException(400, f"equipment must be one of {', '.join(EQUIPMENT)}")
        aliases = d.get("aliases") or []
        if not isinstance(aliases, list):
            raise HTTPException(400, "aliases must be a list")
        # a replay from the offline queue (same client_id) answers with the exercise made the first time
        replay = cid is not None and not seen.first_time("exercise", cid)
        out = guarded(
            lambda: svc.add_exercise(
                str(d.get("name", "")),
                kind,
                [str(a) for a in aliases],
                str(d.get("name_de", "")),
                muscle,
                equipment,
            ).as_dict()
        )
        return {**out, "duplicate": True} if replay else out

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
            w, created = svc.start(str(d.get("title", "")), _id(tid, "template_id"), "app")
            plan = svc.start_plan(w) if created else []
            return {"workout": svc.summary(w.id), "created": created, "plan": plan}

        return guarded(go)

    @router.get("/workouts/offline")
    async def wo_offline(device: Authed, exclude: int | None = None) -> dict[str, Any]:
        """Everything the phone caches to log without a connection (library, templates, ghosts, records)."""
        return {**svc.offline_pack(exclude), "rest_seconds": rest_seconds}

    @router.post("/workouts/sync")
    async def wo_sync(request: Request, device: Authed) -> dict[str, Any]:
        """One workout from the phone's local session, upserted by `client_id` (safe to repeat)."""
        d = await read_json(request, SMALL_BODY * 32)
        out = guarded(lambda: sync_call(svc, d))
        if out.get("finished_now"):
            await svc.finished(out["workout"])
        return out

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
            eid = _id(d.get("exercise_id"), "exercise_id")
            ex = svc.store.exercise(eid) if eid is not None else None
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
        cid = _cid(d.get("client_id"))
        return guarded(
            lambda: logged_payload(
                svc,
                svc.log_text(str(d.get("text", ""))[:200], _id(eid, "exercise_id"), wid, "voice", cid),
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
                ("speed_kmh", 0, 100, False), ("incline_pct", -10, 40, False), ("level", 0, 100, False),
            ):  # fmt: skip
                if k in d:
                    fields[k] = _num(d[k], k, lo, hi, integer)
            if "warmup" in d:
                fields["warmup"] = bool(d["warmup"])
            if "target_reps" in d:
                fields["target_reps"] = _num(d["target_reps"], "target_reps", 0, 1000, True)
            if "target_weight" in d:
                fields["target_weight"] = _num(d["target_weight"], "target_weight", 0, 1000)
            if "superset" in d:
                fields["superset"] = _superset(d["superset"])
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

    def body_int(d: dict[str, Any], key: str) -> int | None:
        return _id(d.get(key), key)

    def stale(e: StaleTemplate) -> HTTPException:
        return HTTPException(409, {"error": "stale", "template": e.template})

    @router.get("/workouts/templates")
    async def wo_templates(device: Authed, archived: bool = False) -> dict[str, Any]:
        """The workout types with last-done and the 'previous' sets of each exercise (same type)."""
        return {"templates": svc.templates(archived)}

    @router.get("/workouts/templates/{tid:int}")
    async def wo_template_get(tid: int, device: Authed) -> dict[str, Any]:
        t = svc.store.template(tid)
        if t is None:
            raise HTTPException(404, "no such template")
        return svc.template_dict(t, history=True)

    @router.post("/workouts/templates")
    async def wo_template_add(request: Request, device: Authed) -> dict[str, Any]:
        """`{workout_id, name?}` saves a finished session as a type; `{name, items?, note?, client_id?}`
        creates one from scratch (a replay with the same client_id answers the first, `duplicate: true`)."""
        d = await read_json(request, SMALL_BODY * 4)
        if "workout_id" in d:
            return guarded(
                lambda: svc.template_dict(
                    svc.save_template(body_int(d, "workout_id") or 0, str(d.get("name", "")))
                )
            )

        def go() -> dict[str, Any]:
            t, created = svc.create_template(
                str(d.get("name", "")), d.get("items"), str(d.get("note") or ""), _cid(d.get("client_id"))
            )
            return {**svc.template_dict(t), **({} if created else {"duplicate": True})}

        return guarded(go)

    @router.put("/workouts/templates/{tid:int}")
    async def wo_template_put(tid: int, request: Request, device: Authed) -> dict[str, Any]:
        """Edit with revision: `{rev, name?, note?, items?, archived?}` -> the new document (`rev` + 1).
        409 `{detail: {error: "stale", template}}` when `rev` is older than the stored one."""
        d = await read_json(request, SMALL_BODY * 4)

        def go() -> dict[str, Any]:
            arch = d.get("archived")
            try:
                t = svc.edit_template(
                    tid,
                    body_int(d, "rev"),
                    name=None if d.get("name") is None else str(d["name"]),
                    items=d.get("items"),
                    note=None if d.get("note") is None else str(d["note"]),
                    archived=None if arch is None else bool(arch),
                )
            except StaleTemplate as e:
                raise stale(e) from e
            return svc.template_dict(t, history=True)

        return guarded(go)

    @router.post("/workouts/templates/{tid:int}/reorder")
    async def wo_template_reorder(tid: int, request: Request, device: Authed) -> dict[str, Any]:
        """`{exercise_ids: [..], rev?}` in the new order (must be exactly the template's exercises)."""
        d = await read_json(request, SMALL_BODY)
        ids = d.get("exercise_ids")
        if not isinstance(ids, list):
            raise HTTPException(400, "exercise_ids must be a list")

        def go() -> dict[str, Any]:
            try:
                t = svc.reorder_template(
                    tid, [int(_id(i, "exercise_ids") or 0) for i in ids], body_int(d, "rev")
                )
            except StaleTemplate as e:
                raise stale(e) from e
            return svc.template_dict(t)

        return guarded(go)

    @router.patch("/workouts/templates/{tid:int}")
    async def wo_template_rename(tid: int, request: Request, device: Authed) -> dict[str, Any]:
        d = await read_json(request, SMALL_BODY)
        name = " ".join(str(d.get("name", "")).split())[:60]
        if not name:
            raise HTTPException(400, "name it")
        if not svc.store.rename_template(tid, name, svc.clock().replace(microsecond=0).isoformat()):
            raise HTTPException(404, "no such template")
        return {"ok": True}

    @router.delete("/workouts/templates/{tid:int}")
    async def wo_template_delete(tid: int, device: Authed, archive: bool = False) -> dict[str, Any]:
        """Deletes the type (past workouts keep their sets); `?archive=true` hides it instead."""
        if not svc.remove_template(tid, archive):
            raise HTTPException(404, "no such template")
        return {"ok": True}

    @router.post("/workouts/{wid:int}/apply")
    async def wo_apply(wid: int, request: Request, device: Authed) -> dict[str, Any]:
        """Write the finish proposals into the type: `{exercise_ids?}` (omit = all not yet applied)
        -> `{applied: [exercise_id], template}`. Repeating it changes nothing."""
        d = await read_json(request, SMALL_BODY)
        ids = d.get("exercise_ids")
        if ids is not None and not isinstance(ids, list):
            raise HTTPException(400, "exercise_ids must be a list")
        return guarded(lambda: svc.apply_proposals(wid, None if ids is None else [int(i) for i in ids]))
