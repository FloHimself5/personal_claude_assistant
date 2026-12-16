"""Cardio entries: speed / incline / level parsed, stored apart from the weight, shown, validated, exposed in
the API; the one-off fix script moves old mistaken weights (dry run, apply, undo)."""

import importlib.util
import json
import sqlite3
from pathlib import Path

import httpx
import pytest
from test_workouts import actions_registry, api, clock, svc  # noqa: F401  (fixtures)

from personal_claude_assistant.workouts.parse import parse
from personal_claude_assistant.workouts.service import describe_sets
from personal_claude_assistant.workouts.store import WorkoutStore


def one(text):
    p = parse(text)
    assert p is not None and len(p.sets) == 1
    return p.sets[0]


def test_parse_treadmill_numbers_apart():
    s = one("treadmill 30 min 11 km/h incline 5%")
    assert (s.seconds, s.speed_kmh, s.incline_pct, s.weight_kg) == (1800, 11.0, 5.0, None)
    s = one("Laufband 5 km 10,5 kmh 2 %")
    assert (s.metres, s.speed_kmh, s.incline_pct) == (5000.0, 10.5, 2.0)
    assert one("treadmill 30 min 7 mph").speed_kmh == pytest.approx(11.27)
    s = one("bike 20 min level 8")
    assert (s.seconds, s.level, s.speed_kmh) == (1200, 8.0, None)
    assert one("rower 2000 m").metres == 2000.0 and parse("bench 3x8 @ 60").sets[0].weight_kg == 60


def test_parse_rejects_silly_numbers():
    assert parse("treadmill 30 min incline 80%") is None
    assert parse("treadmill 30 min 200 km/h") is None
    assert parse("treadmill 30 min 11 km/h 12 km/h") is None


def test_describe_cardio():
    assert (
        describe_sets(parse("treadmill 30 min 11 km/h incline 5%").sets) == "30 min · 11 km/h · 5 % incline"
    )
    assert describe_sets(parse("treadmill 5 km 10 kmh").sets) == "5 km · 10 km/h"
    assert describe_sets(parse("plank 3x60s").sets) == "3×60 s"


def test_log_stores_fields_not_weight(svc):  # noqa: F811
    lg = svc.log_text("treadmill 30 min 11 km/h incline 5%")
    s = svc.store.sets_of(lg.workout.id)[0]
    assert (s.weight_kg, s.seconds, s.speed_kmh, s.incline_pct) == (None, 1800, 11.0, 5.0)
    d = s.as_dict()
    assert d["speed_kmh"] == 11.0 and d["incline_pct"] == 5.0 and d["level"] is None
    svc.finish()
    again = svc.log_text("treadmill +1 rep")  # repeating last time keeps the numbers
    assert again.sets[0].incline_pct == 5.0


def test_validation_messages(svc):  # noqa: F811
    with pytest.raises(ValueError, match="cardio: a weight does not apply"):
        svc.log_text("treadmill 30 min @ 5")
    with pytest.raises(ValueError, match="only for cardio"):
        svc.log_text("bench 3x8 11 km/h")
    with pytest.raises(ValueError, match="no incline"):
        svc.log_text("bike 20 min incline 5%")
    with pytest.raises(ValueError, match="duration or a distance"):
        svc.log_text("treadmill 11 km/h incline 5%")
    with pytest.raises(ValueError, match="do not fit"):
        svc.log_text("treadmill 30 min 11 km/h 20 km")


def test_migration_is_idempotent_and_keeps_old_rows(tmp_path):
    path = tmp_path / "w.db"
    st = WorkoutStore(path)
    wid = st.start("2026-12-01T10:00:00", "", None, "").id
    ex = next(e for e in st.exercises() if e.key == "treadmill")
    st.add_set(wid, ex.id, "2026-12-01T10:00:00", weight_kg=5, seconds=600)
    st.close()
    raw = sqlite3.connect(path)  # simulate a database from before the cardio columns
    for col in ("speed_kmh", "incline_pct", "level"):
        raw.execute(f"ALTER TABLE sets DROP COLUMN {col}")
    raw.commit()
    raw.close()
    for _ in range(2):
        st = WorkoutStore(path)
        s = st.sets_of(wid)[0]
        assert (s.weight_kg, s.speed_kmh, s.incline_pct, s.level) == (5, None, None, None)
        st.close()


async def test_api_payload_and_old_client(api, svc):  # noqa: F811
    app, auth = api
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        ex = (await c.get("/api/v1/workouts/exercises", headers=auth)).json()["exercises"]
        tm = next(e for e in ex if e["key"] == "treadmill")
        bench = next(e for e in ex if e["key"] == "bench_press")
        wid = (await c.post("/api/v1/workouts/start", headers=auth, json={})).json()["workout"]["id"]
        url = f"/api/v1/workouts/{wid}/sets"
        body = {"exercise_id": tm["id"], "seconds": 1800, "speed_kmh": 11, "incline_pct": 5}
        got = (await c.post(url, headers=auth, json=body)).json()["sets"][0]
        assert got["speed_kmh"] == 11 and got["incline_pct"] == 5 and got["weight_kg"] is None
        old = await c.post(url, headers=auth, json={"exercise_id": bench["id"], "weight_kg": 60, "reps": 8})
        assert old.status_code == 200 and old.json()["sets"][0]["incline_pct"] is None
        bad = await c.post(url, headers=auth, json={"exercise_id": tm["id"], "seconds": 60, "weight_kg": 5})
        assert bad.status_code == 400 and "cardio" in bad.text
        patched = await c.patch(f"/api/v1/workouts/sets/{got['id']}", headers=auth, json={"incline_pct": 7})
        assert patched.json()["incline_pct"] == 7
        detail = (await c.get(f"/api/v1/workouts/{wid}", headers=auth)).json()
        assert any(s.get("incline_pct") == 7 for b in detail["exercises"] for s in b["sets"])


# -- the fix script -----------------------------------------------------------------------------------


@pytest.fixture
def fix():
    spec = importlib.util.spec_from_file_location(
        "fix_cardio", Path(__file__).parent.parent / "scripts" / "workouts_fix_cardio.py"
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture
def old_db(tmp_path):
    path = tmp_path / "workouts.db"
    st = WorkoutStore(path)
    ids = {e.key: e.id for e in st.exercises()}
    w1 = st.start("2026-12-15T18:00:00", "", None, "").id
    w2 = st.start("2026-12-16T18:00:00", "", None, "").id
    st.add_set(w1, ids["treadmill"], "2026-12-15T18:00:00", weight_kg=5, seconds=1800)  # incline as kg
    st.add_set(w1, ids["treadmill"], "2026-12-15T18:30:00", weight_kg=18, seconds=600)  # speed as kg
    st.add_set(w1, ids["treadmill"], "2026-12-15T18:40:00", weight_kg=60, seconds=60)  # no fit
    st.add_set(w1, ids["bike"], "2026-12-15T18:50:00", weight_kg=8, seconds=600)  # level
    st.add_set(w2, ids["bench_press"], "2026-12-16T18:00:00", weight_kg=60, reps=8)  # untouched
    st.add_set(w2, ids["treadmill"], "2026-12-16T18:10:00", seconds=600, speed_kmh=9)  # already right
    st.close()
    return path


def read(path):
    db = sqlite3.connect(path)
    rows = db.execute("SELECT id, weight_kg, speed_kmh, incline_pct, level FROM sets ORDER BY id").fetchall()
    db.close()
    return rows


def test_fix_dry_run_changes_nothing(fix, old_db, capsys):
    before = read(old_db)
    assert fix.main(["--db", str(old_db)]) == 0
    out = capsys.readouterr().out
    assert "dry run: 3 set(s) would change" in out and "incline_pct = 5" in out and "left alone" in out
    assert read(old_db) == before
    assert not list(old_db.parent.glob("*.bak-*"))


def test_fix_apply_then_undo(fix, old_db, capsys):
    before = read(old_db)
    assert fix.main(["--db", str(old_db), "--apply"]) == 0
    after = read(old_db)
    assert after[0] == (1, None, None, 5, None) and after[1] == (2, None, 18, None, None)
    assert after[2] == before[2] and after[3] == (4, None, None, None, 8)  # 60 kg untouched
    assert after[4] == before[4] and after[5] == before[5]
    assert len(list(old_db.parent.glob("*.bak-*"))) == 1
    log = next(old_db.parent.glob("*.cardiofix-*.json"))
    assert len(json.loads(log.read_text())["rows"]) == 3
    capsys.readouterr()
    fix.main(["--db", str(old_db)])  # a second run finds only the row left alone
    assert "would change" in capsys.readouterr().out
    assert fix.main(["--db", str(old_db), "--undo", str(log)]) == 0
    assert read(old_db) == before


def test_fix_workout_filter_and_undo_skips_changed_rows(fix, old_db):
    assert fix.main(["--db", str(old_db), "--apply", "--workout", "99"]) == 0  # no such workout
    assert read(old_db)[0][1] == 5
    assert fix.main(["--db", str(old_db), "--apply", "--workout", "1"]) == 0
    log = next(old_db.parent.glob("*.cardiofix-*.json"))
    db = sqlite3.connect(old_db)
    db.execute("UPDATE sets SET incline_pct = 6 WHERE id = 1")  # edited since
    db.commit()
    db.close()
    assert fix.main(["--db", str(old_db), "--undo", str(log)]) == 0
    assert read(old_db)[0] == (1, None, None, 6, None) and read(old_db)[1][1] == 18
