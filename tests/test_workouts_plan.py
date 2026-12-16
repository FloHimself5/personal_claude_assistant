"""Workout types v2: migration, template CRUD with revisions, 'previous = same type', proposals at finish,
the apply endpoint, events and the chat tools."""

import asyncio
import json
import sqlite3
from datetime import datetime, timedelta

import httpx
import pytest
from fastapi import FastAPI

from personal_claude_assistant.app_api.api import app_api_router
from personal_claude_assistant.app_api.devices import DeviceStore
from personal_claude_assistant.channels.app_ch import AppChannel
from personal_claude_assistant.channels.app_log import AppLog
from personal_claude_assistant.core import events as core_events
from personal_claude_assistant.workouts.feature import WorkoutsFeature
from personal_claude_assistant.workouts.service import StaleTemplate, WorkoutService
from personal_claude_assistant.workouts.store import WorkoutStore
from personal_claude_assistant.workouts.tools import workout_tools

T0 = datetime(2026, 12, 7, 18, 0)


class Clock:
    def __init__(self) -> None:
        self.t = T0

    def __call__(self) -> datetime:
        return self.t

    def add(self, **kw) -> None:
        self.t += timedelta(**kw)


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def svc(tmp_path, clock):
    return WorkoutService(WorkoutStore(tmp_path / "workouts.db"), clock=clock)


@pytest.fixture
def api(tmp_path, svc):
    log = AppLog(tmp_path / "app.db", keep_events=20)
    devices = DeviceStore(tmp_path / "app.db")
    f = WorkoutsFeature()
    f.svc = svc
    app = FastAPI()
    app.include_router(
        app_api_router(
            AppChannel(log, "42"), devices, features={"workouts": True}, extra_routes=[f.api_routes]
        )
    )
    code, _ = devices.new_code("42")
    token, _ = devices.redeem(code, "Pixel")
    return app, {"Authorization": f"Bearer {token}"}


def client(app):
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")


def ids(svc):
    return (
        svc.find_exercise("bench press").id,
        svc.find_exercise("squat").id,
        svc.find_exercise("pull-ups").id,
    )


def push_doc(bench, rule=None, **extra):
    return {
        "exercise_id": bench,
        "sets": [{"count": 3, "reps": 8, "weight_kg": 60}],
        "rule": rule or {"kind": "linear"},
        **extra,
    }


def do_workout(svc, tid, bench, reps, clock, kg=60):
    w, _ = svc.start(template_id=tid)
    for r in reps:
        svc.log_sets(svc.store.exercise(bench), [_set(kg, r)], workout_id=w.id)
    clock.add(minutes=50)
    return w, svc.finish(w.id)


def _set(kg, reps):
    from personal_claude_assistant.workouts.parse import SetIn

    return SetIn(weight_kg=kg, reps=reps)


# -- migration -------------------------------------------------------------------------------------


def test_old_schema_db_is_migrated_and_v1_templates_read_as_v2(tmp_path):
    path = tmp_path / "old.db"
    db = sqlite3.connect(path)
    db.executescript(
        """
        CREATE TABLE exercises (id INTEGER PRIMARY KEY AUTOINCREMENT, key TEXT NOT NULL UNIQUE,
            name_en TEXT NOT NULL, name_de TEXT NOT NULL, kind TEXT NOT NULL DEFAULT 'weight',
            aliases TEXT NOT NULL DEFAULT '[]', custom INTEGER NOT NULL DEFAULT 0);
        CREATE TABLE workouts (id INTEGER PRIMARY KEY AUTOINCREMENT, started_at TEXT NOT NULL,
            finished_at TEXT, title TEXT NOT NULL DEFAULT '', template_id INTEGER,
            source TEXT NOT NULL DEFAULT '');
        CREATE TABLE sets (id INTEGER PRIMARY KEY AUTOINCREMENT, workout_id INTEGER NOT NULL,
            exercise_id INTEGER NOT NULL, pos INTEGER NOT NULL DEFAULT 0, weight_kg REAL, reps INTEGER,
            seconds INTEGER, metres REAL, rpe REAL, warmup INTEGER NOT NULL DEFAULT 0,
            done_at TEXT NOT NULL, client_id TEXT UNIQUE);
        CREATE TABLE templates (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL,
            items TEXT NOT NULL DEFAULT '[]', created TEXT NOT NULL, uses INTEGER NOT NULL DEFAULT 0);
        CREATE TABLE prefs (key TEXT PRIMARY KEY, value TEXT NOT NULL);
        INSERT INTO templates (name, items, created) VALUES ('Push A',
            '[{"exercise_id": 1, "sets": [{"weight_kg": 60, "reps": 8, "seconds": null, "metres": null}]}]',
            '2026-12-01T10:00:00');
        """
    )
    db.commit()
    db.close()
    for _ in range(2):  # idempotent: a second open changes nothing
        s = WorkoutStore(path)
        t = s.templates()[0]
        assert (t.name, t.rev, t.archived, t.note, t.updated) == (
            "Push A",
            1,
            False,
            "",
            "2026-12-01T10:00:00",
        )
        it = t.items[0]
        assert it["rule"] == {"kind": "none"} and it["superset"] is None and it["note"] == ""
        assert it["sets"][0]["type"] == "working" and it["sets"][0]["weight_kg"] == 60
        s.close()
    raw = sqlite3.connect(path).execute("SELECT items FROM templates").fetchone()[0]
    assert "rule" not in json.loads(raw)[0]  # upgraded lazily: the stored v1 doc is untouched until edited
    cols = {r[1] for r in sqlite3.connect(path).execute("PRAGMA table_info(sets)")}
    assert {"target_reps", "target_weight", "template_id", "template_rev", "superset"} <= cols


def test_set_rows_carry_targets_and_cardio_stays_intact(svc):
    bench, _, _ = ids(svc)
    t, _ = svc.create_template("Push", [push_doc(bench)])
    w, _ = svc.start(template_id=t.id)
    row = svc.store.add_set(
        w.id, bench, "2026-12-07T18:05:00", reps=8, weight_kg=60, target_reps=8, target_weight=60,
        template_id=t.id, template_rev=t.rev, superset="A", speed_kmh=9.5,
    )  # fmt: skip
    got = svc.store.set(row.id).as_dict()
    assert (got["target_reps"], got["target_weight"], got["template_rev"], got["superset"]) == (8, 60, 1, "A")
    assert got["speed_kmh"] == 9.5
    assert svc.store.workout(w.id).template_rev == 1


# -- template CRUD + revisions ---------------------------------------------------------------------


def test_create_edit_revision_history_and_stale(svc, clock):
    bench, squat, _ = ids(svc)
    t, created = svc.create_template("  Push   A ", [push_doc(bench)], "note", client_id="c1")
    assert created and t.name == "Push A" and t.rev == 1 and t.items[0]["rule"]["kind"] == "linear"
    again, created = svc.create_template("Push A", [], client_id="c1")
    assert not created and again.id == t.id

    clock.add(hours=1)
    t2 = svc.edit_template(t.id, 1, items=[push_doc(bench), push_doc(squat, {"kind": "none"})])
    assert t2.rev == 2 and len(t2.items) == 2 and t2.history[0]["rev"] == 1
    assert len(t2.history[0]["items"]) == 1
    # same content again (a replayed request with an old rev) is accepted and does not bump the revision
    assert svc.edit_template(t.id, 1, items=[push_doc(bench), push_doc(squat, {"kind": "none"})]).rev == 2
    with pytest.raises(StaleTemplate) as e:
        svc.edit_template(t.id, 1, name="Other")
    assert e.value.template["rev"] == 2
    assert svc.edit_template(t.id, 2, name="Push B").rev == 3  # rev None would also be last-writer-wins
    assert svc.edit_template(t.id, None, note="x").rev == 4


def test_history_is_capped_and_unknown_exercise_rejected(svc):
    bench, _, _ = ids(svc)
    t, _ = svc.create_template("T", [push_doc(bench)])
    for i in range(30):
        t = svc.edit_template(t.id, None, name=f"T{i}")
    assert t.rev == 31 and len(t.history) == 20
    with pytest.raises(ValueError):
        svc.edit_template(t.id, None, items=[{"exercise_id": 99999}])
    with pytest.raises(ValueError):
        svc.create_template("  ")


def test_reorder_archive_delete(svc):
    bench, squat, pull = ids(svc)
    t, _ = svc.create_template("Mix", [push_doc(bench), push_doc(squat), push_doc(pull)])
    r = svc.reorder_template(t.id, [pull, bench, squat])
    assert [i["exercise_id"] for i in r.items] == [pull, bench, squat]
    for bad in ([bench, squat], [bench, squat, pull, pull], [bench, squat, 99999]):
        with pytest.raises(ValueError):
            svc.reorder_template(t.id, bad)
    assert svc.remove_template(t.id, archive=True)
    assert svc.templates() == [] and len(svc.templates(archived=True)) == 1
    assert svc.remove_template(t.id) and not svc.remove_template(t.id)


def test_create_from_finished_workout_still_works(svc, clock):
    svc.log_text("bench 3x8 @ 60")
    svc.log_text("row 3x10 @ 50")
    w = svc.finish()
    t = svc.save_template(w["id"], "Push A")
    assert [i["rule"] for i in t.items] == [{"kind": "none"}] * 2 and t.rev == 1
    assert t.items[0]["sets"][0]["weight_kg"] == 60 and len(t.items[0]["sets"]) == 3


def test_previous_is_the_last_session_of_the_same_type(svc, clock):
    bench, squat, _ = ids(svc)
    a, _ = svc.create_template("A", [push_doc(bench)])
    b, _ = svc.create_template("B", [push_doc(bench)])
    # a free bench session and a session of type B must not be 'previous' for type A
    svc.log_text("bench 3x5 @ 100")
    svc.finish()
    clock.add(days=1)
    do_workout(svc, b.id, bench, [8, 8, 8], clock, kg=50)
    clock.add(days=1)
    w_a, _ = do_workout(svc, a.id, bench, [8, 7, 6], clock, kg=60)
    listed = {t["name"]: t for t in svc.templates()}
    prev = listed["A"]["previous"][str(bench)]
    assert [s["reps"] for s in prev] == [8, 7, 6] and prev[0]["weight_kg"] == 60
    assert listed["B"]["previous"][str(bench)][0]["weight_kg"] == 50
    assert listed["A"]["last_done"].startswith("2026-12-09") and listed["A"]["last_workout_id"] == w_a.id
    c, _ = svc.create_template("C", [push_doc(bench)])
    assert svc.template_dict(c)["last_done"] is None and svc.template_dict(c)["previous"] == {}
    # the next start of A offers it in the plan, next to the exercise-wide 'last'
    w2, _ = svc.start(template_id=a.id)
    plan = svc.start_plan(w2)
    assert [s["reps"] for s in plan[0]["previous"]] == [8, 7, 6] and plan[0]["rule"]["kind"] == "linear"


# -- proposals + apply -----------------------------------------------------------------------------


def test_finish_proposes_next_weights_and_apply_writes_them(svc, clock):
    bench, squat, _ = ids(svc)
    t, _ = svc.create_template(
        "Push",
        [push_doc(bench), push_doc(squat, {"kind": "none"}), push_doc(ids(svc)[2], {"kind": "linear"})],
    )
    w, _ = svc.start(template_id=t.id)
    for r in (8, 8, 8):
        svc.log_sets(svc.store.exercise(bench), [_set(60, r)], workout_id=w.id)
    svc.log_sets(svc.store.exercise(squat), [_set(100, 5)], workout_id=w.id)
    summary = svc.finish(w.id)
    props = {p["exercise_id"]: p for p in summary["proposals"]}
    assert list(props) == [bench]  # none rule and skipped exercise: nothing to confirm
    p = props[bench]
    assert p["action"] == "increase" and [s["weight_kg"] for s in p["next"]] == [62.5] * 3
    assert p["current"][0]["weight_kg"] == 60 and p["applied"] is False
    assert svc.store.template(t.id).items[0]["sets"][0]["weight_kg"] == 60  # nothing written yet

    out = svc.apply_proposals(w.id)
    assert out["applied"] == [bench] and out["template"]["rev"] == 2
    assert out["template"]["items"][0]["sets"][0]["weight_kg"] == 62.5
    assert svc.apply_proposals(w.id)["applied"] == []  # idempotent
    assert svc.store.template(t.id).rev == 2
    assert svc.summary(w.id)["proposals"][0]["applied"] is True


def test_miss_counts_in_the_rule_when_applied_then_deloads(svc, clock):
    bench, _, _ = ids(svc)
    t, _ = svc.create_template("Push", [push_doc(bench, {"kind": "linear", "deload_after": 2})])
    w1, s1 = do_workout(svc, t.id, bench, [8, 8, 5], clock)
    assert s1["proposals"][0]["action"] == "miss" and s1["proposals"][0]["fails"] == 1
    svc.apply_proposals(w1.id)
    assert svc.store.template(t.id).items[0]["rule"]["fails"] == 1
    clock.add(days=2)
    w2, s2 = do_workout(svc, t.id, bench, [8, 6, 5], clock)
    assert s2["proposals"][0]["action"] == "deload"
    svc.apply_proposals(w2.id, [bench])
    item = svc.store.template(t.id).items[0]
    assert [s["weight_kg"] for s in item["sets"]] == [55.0] * 3 and item["rule"]["fails"] == 0


def test_targets_logged_on_sets_beat_the_template_reps(svc, clock):
    bench, _, _ = ids(svc)
    t, _ = svc.create_template("Push", [push_doc(bench)])
    w, _ = svc.start(template_id=t.id)
    from personal_claude_assistant.workouts.parse import SetIn

    rows = [SetIn(weight_kg=60, reps=6, target_reps=6, target_weight=60) for _ in range(3)]
    svc.log_sets(svc.store.exercise(bench), rows, workout_id=w.id)
    assert svc.finish(w.id)["proposals"][0]["action"] == "increase"


def test_no_proposals_for_free_workouts_and_apply_errors(svc):
    svc.log_text("bench 3x8 @ 60")
    s = svc.finish()
    assert s["proposals"] == []
    with pytest.raises(LookupError):
        svc.apply_proposals(s["id"])


def test_bodyweight_exercise_in_a_type_gets_no_proposal(svc, clock):
    _, _, pull = ids(svc)
    t, _ = svc.create_template(
        "Pull", [{"exercise_id": pull, "sets": [{"count": 3, "reps": 8}], "rule": {"kind": "linear"}}]
    )
    w, _ = svc.start(template_id=t.id)
    svc.log_sets(svc.store.exercise(pull), [_set(None, 8)] * 3, workout_id=w.id)
    assert svc.finish(w.id)["proposals"] == []


# -- API -------------------------------------------------------------------------------------------


async def test_api_template_crud_revision_conflict_reorder_archive(api, svc):
    app, auth = api
    bench, squat, _ = ids(svc)
    async with client(app) as c:
        p = "/api/v1/workouts/templates"
        r = await c.post(
            p, headers=auth, json={"name": "Push", "items": [push_doc(bench)], "client_id": "t-1"}
        )
        assert r.status_code == 200
        t = r.json()
        assert t["rev"] == 1 and t["items"][0]["rule"]["kind"] == "linear" and "history" not in t
        assert t["previous"] == {} and t["last_done"] is None and t["exercises"] == [t["exercises"][0]]
        dup = (await c.post(p, headers=auth, json={"name": "Push", "client_id": "t-1"})).json()
        assert dup["id"] == t["id"] and dup["duplicate"] is True

        put = await c.put(
            f"{p}/{t['id']}", headers=auth, json={"rev": 1, "items": [push_doc(bench), push_doc(squat)]}
        )
        assert put.status_code == 200 and put.json()["rev"] == 2 and len(put.json()["history"]) == 1
        stale = await c.put(f"{p}/{t['id']}", headers=auth, json={"rev": 1, "name": "Late"})
        assert stale.status_code == 409
        assert stale.json()["detail"]["error"] == "stale" and stale.json()["detail"]["template"]["rev"] == 2
        assert (await c.put(f"{p}/{t['id']}", headers=auth, json={"rev": 2, "items": "x"})).status_code == 400
        bad = await c.put(
            f"{p}/{t['id']}", headers=auth, json={"items": [{"exercise_id": bench, "rule": {"kind": "x"}}]}
        )
        assert bad.status_code == 400
        assert (await c.put(f"{p}/999", headers=auth, json={"name": "x"})).status_code == 404

        ro = await c.post(
            f"{p}/{t['id']}/reorder", headers=auth, json={"exercise_ids": [squat, bench], "rev": 2}
        )
        assert [i["exercise_id"] for i in ro.json()["items"]] == [squat, bench] and ro.json()["rev"] == 3
        assert (
            await c.post(f"{p}/{t['id']}/reorder", headers=auth, json={"exercise_ids": [squat]})
        ).status_code == 400

        assert (await c.patch(f"{p}/{t['id']}", headers=auth, json={"name": "Push Z"})).json() == {"ok": True}
        got = (await c.get(f"{p}/{t['id']}", headers=auth)).json()
        assert got["name"] == "Push Z" and got["rev"] == 4 and got["history"]
        assert (await c.get(p, headers=auth)).json()["templates"][0]["name"] == "Push Z"

        assert (await c.delete(f"{p}/{t['id']}?archive=true", headers=auth)).status_code == 200
        assert (await c.get(p, headers=auth)).json()["templates"] == []
        assert len((await c.get(f"{p}?archived=true", headers=auth)).json()["templates"]) == 1
        assert (await c.delete(f"{p}/{t['id']}", headers=auth)).status_code == 200
        assert (await c.delete(f"{p}/{t['id']}", headers=auth)).status_code == 404


async def test_api_run_finish_payload_has_proposals_and_apply_endpoint(api, svc, clock):
    app, auth = api
    bench, _, _ = ids(svc)
    async with client(app) as c:
        p = "/api/v1/workouts"
        t = (
            await c.post(f"{p}/templates", headers=auth, json={"name": "Push", "items": [push_doc(bench)]})
        ).json()
        st = (await c.post(f"{p}/start", headers=auth, json={"template_id": t["id"]})).json()
        wid = st["workout"]["id"]
        assert st["plan"][0]["rule"]["kind"] == "linear" and st["plan"][0]["previous"] == []
        assert st["workout"]["template_rev"] == 1
        for i in range(3):
            body = {
                "exercise_id": bench, "weight_kg": 60, "reps": 8, "client_id": f"s{i}",
                "target_reps": 8, "target_weight": 60, "superset": "A",
            }  # fmt: skip
            row = (await c.post(f"{p}/{wid}/sets", headers=auth, json=body)).json()["sets"][0]
            assert row["target_reps"] == 8 and row["superset"] == "A" and row["template_id"] == t["id"]
        fin = (await c.post(f"{p}/{wid}/finish", headers=auth)).json()
        assert fin["proposals"][0]["action"] == "increase"
        ap = await c.post(f"{p}/{wid}/apply", headers=auth, json={"exercise_ids": [bench]})
        assert (
            ap.json()["applied"] == [bench]
            and ap.json()["template"]["items"][0]["sets"][0]["weight_kg"] == 62.5
        )
        assert (await c.post(f"{p}/{wid}/apply", headers=auth, json={})).json()["applied"] == []
        assert (await c.post(f"{p}/{wid}/apply", headers=auth, json={"exercise_ids": "x"})).status_code == 400
        assert (await c.post(f"{p}/9999/apply", headers=auth, json={})).status_code == 404
        # the next start shows 'previous' from this session and the new target
        clock.add(days=1)
        nxt = (await c.post(f"{p}/start", headers=auth, json={"template_id": t["id"]})).json()
        assert nxt["plan"][0]["sets"][0]["weight_kg"] == 62.5 and len(nxt["plan"][0]["previous"]) == 3
        # offline pack and state carry the v2 templates
        assert (await c.get(f"{p}/offline", headers=auth)).json()["templates"][0]["rev"] == 2
        assert (await c.get(f"{p}/state", headers=auth)).json()["templates"][0]["items"][0]["rule"]


async def test_api_sync_carries_targets_and_returns_proposals(api, svc):
    app, auth = api
    bench, _, _ = ids(svc)
    t, _ = svc.create_template("Push", [push_doc(bench)])
    async with client(app) as c:
        sets = [
            {"client_id": f"s{i}", "exercise_id": bench, "weight_kg": 60, "reps": 8, "target_reps": 8,
             "target_weight": 60, "done_at": "2026-12-07T18:05:00"}
            for i in range(3)
        ]  # fmt: skip
        body = {"client_id": "w-1", "started_at": "2026-12-07T18:00:00", "template_id": t.id, "sets": sets}
        r = (await c.post("/api/v1/workouts/sync", headers=auth, json=body)).json()
        assert r["workout"]["proposals"] == [] and r["workout"]["template_rev"] == 1
        r = (
            await c.post(
                "/api/v1/workouts/sync", headers=auth, json={**body, "finished_at": "2026-12-07T19:00:00"}
            )
        ).json()
        assert r["finished_now"] and r["workout"]["proposals"][0]["action"] == "increase"
        again = (
            await c.post(
                "/api/v1/workouts/sync", headers=auth, json={**body, "finished_at": "2026-12-07T19:00:00"}
            )
        ).json()
        assert again["workout"]["proposals"] == r["workout"]["proposals"]  # computed once


# -- events ----------------------------------------------------------------------------------------


async def test_events_for_app_created_workouts_and_finish_proposal_counts(api, svc, clock):
    app, auth = api
    bus = core_events.reset_bus()
    seen = []
    bus.subscribe("workouts.started", seen.append)
    bus.subscribe("workouts.finished", seen.append)
    bench, _, _ = ids(svc)
    t, _ = svc.create_template("Push", [push_doc(bench)])
    row = {"exercise_id": bench, "weight_kg": 60, "reps": 8, "done_at": "2026-12-07T18:05:00"}
    async with client(app) as c:
        live = {"client_id": "w-live", "started_at": "2026-12-07T18:00:00", "template_id": t.id}
        await c.post(
            "/api/v1/workouts/sync", headers=auth, json={**live, "sets": [{**row, "client_id": "a"}]}
        )
        await c.post(
            "/api/v1/workouts/sync", headers=auth, json={**live, "sets": [{**row, "client_id": "a"}]}
        )
        done = {
            "client_id": "w-late",
            "started_at": "2026-12-06T18:00:00",
            "finished_at": "2026-12-06T19:00:00",
        }
        await c.post(
            "/api/v1/workouts/sync", headers=auth, json={**done, "sets": [{**row, "client_id": "b"}]}
        )
        sets = [{**row, "client_id": f"a{i}", "target_reps": 8} for i in range(3)]
        fin = {**live, "finished_at": "2026-12-07T19:00:00", "sets": sets}
        await c.post("/api/v1/workouts/sync", headers=auth, json=fin)
    for _ in range(4):
        await asyncio.sleep(0)
    kinds = [(e.kind, e.source) for e in seen]
    assert (
        kinds.count(("started", "app")) == 1
    )  # once for the live workout; none for the late one, none on repeat
    assert [e for e in seen if e.kind == "started"][0].template_id == t.id
    fins = [e for e in seen if e.kind == "finished"]
    assert len(fins) == 2
    live_fin = next(e for e in fins if e.template_id == t.id)
    assert (live_fin.proposals, live_fin.increases, live_fin.deloads) == (1, 1, 0)
    core_events.reset_bus()


# -- chat tools ------------------------------------------------------------------------------------


def tool(svc, name):
    return next(t for t in workout_tools(svc) if t.name == name)


async def test_chat_tools_list_types_and_edit_targets_in_one_call(svc):
    bench, _, _ = ids(svc)
    types, plan = tool(svc, "workout_types"), tool(svc, "workout_plan")
    assert "No workout types" in (await types.handler({}))["content"][0]["text"]
    t, _ = svc.create_template("Push A", [push_doc(bench)])
    out = (await types.handler({}))["content"][0]["text"]
    assert "Push A" in out and "linear" in out and "Bench press" in out
    shown = (await plan.handler({"template": "push"}))["content"][0]["text"]
    assert "Push A (rev 1)" in shown and "[linear]" in shown
    edited = await plan.handler(
        {
            "template": "push a",
            "exercise": "bench",
            "text": "4x6 @ 65",
            "rule": "double",
            "rep_min": 6,
            "rep_max": 8,
        }
    )
    text = edited["content"][0]["text"]
    assert "rev 2" in text and "[double]" in text
    item = svc.store.template(t.id).items[0]
    assert len(item["sets"]) == 4 and item["sets"][0]["weight_kg"] == 65 and item["rule"]["rep_max"] == 8
    bad = (await plan.handler({"template": "push", "exercise": "bench", "text": "gibberish"}))["content"][0][
        "text"
    ]
    assert bad.startswith("Error")
    assert (await plan.handler({"template": "nope"}))["content"][0]["text"].startswith("Error")
