"""Workouts: library, parser (EN/DE), store, PRs/e1RM, service, tools, fast path, API, weekly line,
partner summary (counts only) and privacy (each instance has its own db)."""

from datetime import date, datetime, timedelta
from types import SimpleNamespace

import httpx
import pytest
from fakes import FakeChannel
from fastapi import FastAPI

from personal_claude_assistant.app_api.api import app_api_router
from personal_claude_assistant.app_api.devices import DeviceStore
from personal_claude_assistant.channels.app_ch import AppChannel
from personal_claude_assistant.channels.app_log import AppLog
from personal_claude_assistant.config import Settings, WorkoutsConfig
from personal_claude_assistant.core.actions import ActionRegistry, set_registry
from personal_claude_assistant.core.feature import FeatureContext
from personal_claude_assistant.core.features_registry import load_features
from personal_claude_assistant.core.interfaces import IncomingMessage
from personal_claude_assistant.fastpath.service import FastPath
from personal_claude_assistant.messages.store import MessageStore
from personal_claude_assistant.workouts.cards import register_undo
from personal_claude_assistant.workouts.feature import WorkoutsFeature
from personal_claude_assistant.workouts.library import STARTER, keys_for, norm
from personal_claude_assistant.workouts.parse import parse
from personal_claude_assistant.workouts.service import WorkoutService, describe_sets
from personal_claude_assistant.workouts.share import partner_hook, summary_text
from personal_claude_assistant.workouts.stats import e1rm
from personal_claude_assistant.workouts.store import WorkoutStore

T0 = datetime(2026, 12, 7, 18, 0)  # a Monday


class Clock:
    def __init__(self, t: datetime = T0) -> None:
        self.t = t

    def __call__(self) -> datetime:
        return self.t

    def add(self, **kw) -> None:
        self.t += timedelta(**kw)


@pytest.fixture(autouse=True)
def actions_registry():
    set_registry(ActionRegistry())
    yield
    set_registry(None)


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def svc(tmp_path, clock):
    return WorkoutService(WorkoutStore(tmp_path / "workouts.db"), clock=clock)


def sets_of(p):
    return [(s.weight_kg, s.reps, s.seconds, s.metres, s.warmup) for s in p.sets]


# -- library ---------------------------------------------------------------------------------------


def test_library_aliases_are_unique_and_bilingual():
    seen: dict[str, str] = {}
    for key, en, de, kind, aliases in STARTER:
        assert kind in ("weight", "bodyweight", "time", "distance") and en and de
        for k in keys_for(en, de, aliases):
            assert k not in seen, f"{k} in {seen.get(k)} and {key}"
            seen[k] = key
    assert len(STARTER) >= 55
    assert norm("Bankdrücken") == "bankdruecken" and norm("Pull-ups") == "pull ups"


# -- parser ----------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text,exercise,first,n",
    [
        ("bench 3x8 @ 60kg", "bench", (60.0, 8, None, None, False), 3),
        ("3x8 @ 60kg", "", (60.0, 8, None, None, False), 3),
        ("Bankdrücken 3×8 mit 60", "bankdrücken", (60.0, 8, None, None, False), 3),
        ("3 Sätze à 8 mit 60 Kilo", "", (60.0, 8, None, None, False), 3),
        ("3 sets of 8 reps at 60", "", (60.0, 8, None, None, False), 3),
        ("Kniebeuge 5×5 mit 80", "kniebeuge", (80.0, 5, None, None, False), 5),
        ("Ich habe Bankdrücken 3x8 mit 60 gemacht", "bankdrücken", (60.0, 8, None, None, False), 3),
        ("60 kg x 8", "", (60.0, 8, None, None, False), 1),
        ("100x5", "", (100.0, 5, None, None, False), 1),
        ("pull-ups 3x10", "pull-ups", (None, 10, None, None, False), 3),
        ("10 Klimmzüge", "klimmzüge", (None, 10, None, None, False), 1),
        ("plank 3x60s", "plank", (None, None, 60, None, False), 3),
        ("Plank 1 Min", "plank", (None, None, 60, None, False), 1),
        ("rower 2000 m", "rower", (None, None, None, 2000.0, False), 1),
        ("Laufband 5 km", "laufband", (None, None, None, 5000.0, False), 1),
        ("warm-up bench 5x40", "bench", (None, 40, None, None, True), 5),
        ("bench 2,5 kg x 10", "bench", (2.5, 10, None, None, False), 1),
    ],
)
def test_parse_en_de(text, exercise, first, n):
    p = parse(text)
    assert p is not None and p.exercise == exercise
    assert sets_of(p)[0] == first and len(p.sets) == n


def test_parse_lb_rpe_and_relative():
    p = parse("bench 3x8 at 135 lb")
    assert p.sets[0].weight_kg == pytest.approx(61.23)
    assert parse("3x8 mit 135", unit="lb").sets[0].weight_kg == pytest.approx(61.23)
    assert parse("squat 5x5 @ 100 rpe 8").sets[0].rpe == 8
    p = parse("bench +2.5")
    assert p.relative and p.plus_kg == 2.5 and p.exercise == "bench"
    assert parse("Bankdrücken +2,5 kg").plus_kg == 2.5
    assert parse("squat +1 rep").plus_reps == 1
    p = parse("pull-ups 3x8 +10 kg")
    assert len(p.sets) == 3 and p.plus_kg == 10 and p.sets[0].weight_kg is None


@pytest.mark.parametrize(
    "text",
    [
        "turn on the light",
        "call mom at 5",
        "bench 60 kg",
        "3x60kg",
        "3 sets",
        "bench 3x8 @ 60 +2.5",
        "20x8x3x2",
    ],
)
def test_parse_rejects(text):
    assert parse(text) is None


# -- stats -----------------------------------------------------------------------------------------


def test_e1rm_epley():
    assert e1rm(100, 1) == 100
    assert e1rm(100, 5) == pytest.approx(116.7)
    assert e1rm(60, 8) == 76.0
    assert e1rm(None, 5) is None and e1rm(60, 0) is None


# -- store / service -------------------------------------------------------------------------------


def test_store_seeds_once_and_keeps_custom(tmp_path):
    s = WorkoutStore(tmp_path / "w.db")
    n = len(s.exercises())
    s.add_exercise("custom_x", "Sled push", "Schlitten", "weight", ["sled"])
    s.close()
    s2 = WorkoutStore(tmp_path / "w.db")
    assert len(s2.exercises()) == n + 1


def test_log_text_auto_starts_and_resolves_aliases(svc):
    lg = svc.log_text("Bankdrücken 3×8 mit 60")
    assert lg.started and lg.exercise.key == "bench_press" and len(lg.sets) == 3
    assert svc.log_text("bench 3x8 @ 62.5").workout.id == lg.workout.id  # same open workout
    assert svc.find_exercise("Klimmzüge").key == "pull_up"
    with pytest.raises(LookupError):
        svc.log_text("zumba 3x8")
    with pytest.raises(ValueError):
        svc.log_text("bench lots")


def test_prs_need_history_and_ignore_warmups(svc, clock):
    first = svc.log_text("squat 5x5 @ 100")
    assert first.prs == {}  # the first session is the baseline
    svc.finish()
    clock.add(days=2)
    assert svc.log_text("warm-up squat 1x5 @ 140").prs == {}
    lg = svc.log_text("squat 1x5 @ 105")
    kinds = next(iter(lg.prs.values()))
    assert "weight" in kinds and "e1rm" in kinds
    lg = svc.log_text("squat 1x7 @ 100")  # more reps at 100 than ever
    assert "reps" in next(iter(lg.prs.values()))


def test_relative_logging(svc, clock):
    svc.log_text("bench 3x8 @ 60")
    svc.finish()
    clock.add(days=3)
    lg = svc.log_text("bench +2.5")
    assert [(s.weight_kg, s.reps) for s in lg.sets] == [(62.5, 8)] * 3
    svc.finish()
    clock.add(days=3)
    lg = svc.log_text("bench +1 rep")
    assert [(s.weight_kg, s.reps) for s in lg.sets] == [(62.5, 9)] * 3
    lg = svc.log_text("pull-ups 3x8 +10 kg")  # bodyweight: added weight
    assert lg.sets[0].weight_kg == 10
    with pytest.raises(LookupError):
        svc.log_text("deadlift +5")


def test_stale_workout_closes_and_finish_summary(svc, clock):
    w = svc.log_text("bench 3x8 @ 60").workout
    clock.add(hours=5)
    assert svc.active() is None
    assert svc.store.workout(w.id).finished_at == T0.isoformat()
    w2, created = svc.start("Push")
    assert created
    svc.log_text("ohp 3x5 @ 40")
    s = svc.finish()
    assert s["sets"] == 3 and s["volume"] == 600 and s["exercises"][0]["name"] == "Overhead press"
    w3, _ = svc.start()
    with pytest.raises(LookupError):
        svc.finish()  # empty: deleted, not saved
    assert svc.store.workout(w3.id) is None


def test_last_history_progress_weeks(svc, clock):
    svc.log_text("squat 5x5 @ 80")
    svc.finish()
    clock.add(days=7)
    svc.log_text("squat 5x5 @ 85")
    svc.finish()
    ex = svc.find_exercise("squat")
    assert svc.last_text(ex) == "Squat on 2026-12-14: 5×5 · 85 kg."
    h = svc.history(ex.id, "4w")
    assert [p["top_weight"] for p in h["points"]] == [80, 85]
    assert h["points"][1]["pr"] and not h["points"][0]["pr"]
    assert h["points"][1]["volume"] == 2125 and h["records"]["weight_kg"] == 85
    assert "2 sessions" in svc.progress_text(ex)
    wk = svc.weeks("4w")
    assert len(wk) == 4 and [w["sessions"] for w in wk[-2:]] == [1, 1]


def test_count_between_dates_and_datetimes(svc, clock):
    svc.log_text("bench 3x8 @ 60")
    svc.finish()
    clock.add(days=1)
    svc.log_text("bench 3x8 @ 60")  # still open: not counted
    assert svc.count_between(date(2026, 12, 7), date(2026, 12, 7)) == 1  # dates: both ends included
    assert svc.count_between(date(2026, 12, 1), date(2026, 12, 6)) == 0
    assert svc.count_between(datetime(2026, 12, 7), datetime(2026, 12, 8)) == 1
    svc.finish()
    assert svc.count_between(date(2026, 12, 7), date(2026, 12, 13)) == 2


def test_health_weekly_uses_count_between(svc):
    from personal_claude_assistant.health_weekly.feature import workouts_lookup

    order = [f.name for f in load_features()]
    assert order.index("workouts") < order.index("health_weekly") < len(order)
    assert order.index("workouts") < order.index("fastpath")
    fn = workouts_lookup(svc)
    assert fn is not None and fn(date(2026, 12, 1), date(2026, 12, 7)) == 0


def test_week_line_is_calm(svc, clock):
    assert svc.week_line() is None
    svc.log_text("squat 5x5 @ 100")
    svc.finish()
    clock.add(days=2)
    svc.log_text("squat 1x5 @ 105")
    svc.finish()
    line = svc.week_line()
    assert line.startswith("🏋 Training: 2 sessions · 6 sets · 3 t")
    assert line.endswith(" · PR: Squat 105 kg × 5")
    assert "streak" not in line.lower()


def test_templates(svc):
    svc.log_text("bench 3x8 @ 60")
    svc.log_text("row 3x10 @ 50")
    w = svc.finish()
    assert svc.summary(w["id"])["exercises"][0]["key"] == "bench_press"
    t = svc.save_template(w["id"], "Push A")
    assert [i["exercise_id"] for i in t.items] == [svc.find_exercise("bench").id, svc.find_exercise("row").id]
    w2, _ = svc.start(template_id=t.id)
    assert w2.title == "Push A" and svc.store.template(t.id).uses == 1
    assert svc.find_template("push").id == t.id


def test_units_and_describe(svc):
    assert svc.unit == "kg"
    svc.set_prefs(unit="lb", share_partner=True)
    assert svc.prefs() == {"unit": "lb", "share_partner": True}
    lg = svc.log_text("bench 3x8 @ 135")  # bare number = lb now
    assert lg.sets[0].weight_kg == pytest.approx(61.23)
    assert describe_sets(lg.sets, "lb") == "3×8 · 135 lb"
    with pytest.raises(ValueError):
        svc.set_prefs(unit="stone")


def test_undo(svc):
    lg = svc.log_text("bench 3x8 @ 60")
    assert svc.undo([s.id for s in lg.sets]) == 3
    assert svc.store.workout(lg.workout.id) is None  # auto-started and now empty
    svc.log_text("bench 3x8 @ 60")
    svc.log_text("plank 3x60s")
    assert svc.undo_last() == "Removed 3 set(s) of Plank."


# -- privacy ---------------------------------------------------------------------------------------


def _feature(tmp_path, name):
    settings = Settings()
    settings.data_dir = tmp_path / name / "data"
    settings.base_dir = tmp_path / name
    f = WorkoutsFeature()
    ctx = FeatureContext(settings, {}, settings.data_dir)
    return f, f.build(ctx, WorkoutsConfig())


def test_each_instance_has_its_own_data(tmp_path):
    fa, a = _feature(tmp_path, "alex")
    fs, s = _feature(tmp_path, "sam")
    a.log_text("bench 3x8 @ 60")
    assert s.store.all_sets() == [] and s.week_line() is None
    assert a.store.path != s.store.path and str(tmp_path / "alex") in str(a.store.path)
    assert WorkoutsFeature.share_point is None  # not shareable via jarvis-instances share


async def test_partner_summary_counts_only_and_off_by_default(svc, tmp_path):
    db = tmp_path / "shared" / "messages.db"
    db.parent.mkdir()
    hook = partner_hook(svc, lambda: MessageStore(db), "alex", ["sam"], "Alex")
    svc.on_finish.append(hook)
    svc.log_text("bench 3x8 @ 60")
    await svc.finished(svc.finish())
    store = MessageStore(db)
    assert store.recent("sam") == []  # default off
    svc.set_prefs(share_partner=True)
    svc.log_text("squat 5x5 @ 100")
    await svc.finished(svc.finish())
    (m,) = store.recent("sam")
    assert m.text == summary_text("Alex", 2) == "🏋 Alex: 2 workouts this week."
    assert "100" not in m.text and "squat" not in m.text.lower()


# -- tools -----------------------------------------------------------------------------------------


async def test_tools(svc):
    from personal_claude_assistant.workouts.tools import NAMES, create_workouts_server, workout_tools

    ch = FakeChannel()
    register_undo(svc, {"fake": ch})
    tools = {t.name: t for t in workout_tools(svc, ch, "c1")}
    assert sorted(f"mcp__workouts__{n}" for n in tools) == sorted(NAMES)
    out = (await tools["workout_log"].handler({"text": "Bankdrücken 3×8 mit 60", "lang": "de"}))["content"][0]
    assert "Bankdrücken 3×8 · 60 kg" in out["text"]
    text, labels, card, _ = ch.actions[-1]
    assert labels == ["undo"] and card.buttons[0].label == "Rückgängig"
    await ch.on_action("undo")
    assert svc.store.all_sets() == []
    await tools["workout_log"].handler({"text": "squat 5x5 @ 100"})
    res = await tools["workout_last"].handler({"exercise": "Kniebeuge"})
    assert "Squat on 2026-12-07: 5×5 · 100 kg" in res["content"][0]["text"]
    res = await tools["workout_finish"].handler({})
    assert "25 sets" in res["content"][0]["text"] or "5 sets" in res["content"][0]["text"]
    res = await tools["workout_log"].handler({"text": "zumba 3x8"})
    assert res["content"][0]["text"].startswith("Error")
    assert "Squat" in (await tools["workout_progress"].handler({"exercise": "squat"}))["content"][0]["text"]
    assert "1 session" in (await tools["workout_week"].handler({}))["content"][0]["text"]
    server, names = create_workouts_server(svc)
    assert server is not None and names == NAMES


# -- fast path -------------------------------------------------------------------------------------


def _msg(text):
    return IncomingMessage(channel="fake", chat_id="c1", user_id="u", text=text)


async def test_fastpath_logs_with_card_and_undo(svc):
    ch = FakeChannel()
    register_undo(svc, {"fake": ch})
    fp = FastPath({"workouts"}, workouts=svc, channels={"fake": ch})
    assert await fp.handle(_msg("Kniebeuge 5×5 mit 80")) == ""
    text, labels, card, _ = ch.actions[-1]
    assert card.title == "Kniebeuge 5×5 · 80 kg" and labels == ["undo"]
    assert len(svc.store.all_sets()) == 5
    await ch.on_action("undo")
    assert svc.store.all_sets() == [] and "Entfernt" in ch.sent[-1].text
    assert await fp.handle(_msg("bench 3x8 @ 60kg")) == ""
    assert ch.actions[-1][2].title == "Bench press 3×8 · 60 kg"


@pytest.mark.parametrize(
    "text",
    [
        "what did I bench last time?",
        "zumba 3x8",
        "bench +2.5",  # no earlier session to add to
        "bench 3x8 at 60 and then squat 5x5",
        "kitchen light off",
        "I want to bench 3x8 at 60 tomorrow",
    ],
)
async def test_fastpath_falls_through(svc, text):
    fp = FastPath({"workouts"}, workouts=svc, channels={"fake": FakeChannel()})
    assert await fp.handle(_msg(text)) is None
    assert svc.store.all_sets() == []


async def test_fastpath_logs_no_weights(svc, caplog):
    fp = FastPath({"workouts"}, workouts=svc, channels={"fake": FakeChannel()})
    with caplog.at_level("INFO"):
        await fp.handle(_msg("bench 3x8 @ 60"))
    assert "60" not in caplog.text and "bench" not in caplog.text.lower()


def test_fastpath_without_feature_drops_intent():
    assert "workouts" not in FastPath({"workouts"}).intents


# -- weekly collector ------------------------------------------------------------------------------


async def test_weekly_collector(tmp_path):
    from personal_claude_assistant.routines.collectors import KINDS

    f, s = _feature(tmp_path, "alex")
    fn = f.collectors()["workouts"]
    assert "workouts" in KINDS["weekly"]
    ctx = SimpleNamespace(now=datetime.now())
    assert await fn(ctx, "weekly") is None
    s.log_text("bench 3x8 @ 60")
    s.finish()
    assert (await fn(ctx, "weekly"))[0].startswith("🏋 Training: 1 session")
    assert await fn(ctx, "briefing") is None


# -- API -------------------------------------------------------------------------------------------


@pytest.fixture
def api(tmp_path, svc):
    log = AppLog(tmp_path / "app.db", keep_events=20)
    ch = AppChannel(log, "42")
    devices = DeviceStore(tmp_path / "app.db")
    f = WorkoutsFeature()
    f.svc = svc
    app = FastAPI()
    app.include_router(app_api_router(ch, devices, features={"workouts": True}, extra_routes=[f.api_routes]))
    code, _ = devices.new_code("42")
    token, _ = devices.redeem(code, "Pixel")
    return app, {"Authorization": f"Bearer {token}"}


async def test_api_flow(api, svc, clock):
    app, auth = api
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        assert (await c.get("/api/v1/workouts/state")).status_code == 401
        st = (await c.get("/api/v1/workouts/state", headers=auth)).json()
        assert st["unit"] == "kg" and st["active"] is None and st["rest_seconds"] == 120
        ex = (await c.get("/api/v1/workouts/exercises", headers=auth)).json()["exercises"]
        bench = next(e for e in ex if e["key"] == "bench_press")
        w = (await c.post("/api/v1/workouts/start", headers=auth, json={"title": "Push"})).json()
        wid = w["workout"]["id"]
        body = {"exercise_id": bench["id"], "weight_kg": 60, "reps": 8, "client_id": "a1"}
        r = await c.post(f"/api/v1/workouts/{wid}/sets", headers=auth, json=body)
        assert r.status_code == 200 and r.json()["sets"][0]["reps"] == 8
        again = await c.post(f"/api/v1/workouts/{wid}/sets", headers=auth, json=body)  # offline retry
        assert again.json()["sets"][0]["id"] == r.json()["sets"][0]["id"]
        bad = {"exercise_id": bench["id"], "weight_kg": "x", "reps": 8}
        assert (await c.post(f"/api/v1/workouts/{wid}/sets", headers=auth, json=bad)).status_code == 400
        assert (
            await c.post(f"/api/v1/workouts/{wid}/sets", headers=auth, json={"exercise_id": 9999, "reps": 1})
        ).status_code == 404
        r = await c.post(
            f"/api/v1/workouts/{wid}/log",
            headers=auth,
            json={"text": "2x8 mit 62,5", "exercise_id": bench["id"]},
        )
        assert [s["weight_kg"] for s in r.json()["sets"]] == [62.5, 62.5]
        assert (
            await c.post(f"/api/v1/workouts/{wid}/log", headers=auth, json={"text": "hmm"})
        ).status_code == 400
        sid = r.json()["sets"][1]["id"]
        assert (await c.patch(f"/api/v1/workouts/sets/{sid}", headers=auth, json={"reps": 7})).json()[
            "reps"
        ] == 7
        assert (await c.delete(f"/api/v1/workouts/sets/{sid}", headers=auth)).json() == {"ok": True}
        st = (await c.get("/api/v1/workouts/state", headers=auth)).json()
        assert st["active"]["id"] == wid and st["active"]["sets"] == 2
        fin = (await c.post(f"/api/v1/workouts/{wid}/finish", headers=auth)).json()
        assert fin["finished_at"] and fin["volume"] == 60 * 8 + 62.5 * 8
        t = (await c.post("/api/v1/workouts/templates", headers=auth, json={"workout_id": wid})).json()
        assert t["name"] == "Push"
        assert (
            await c.patch(f"/api/v1/workouts/templates/{t['id']}", headers=auth, json={"name": "Push A"})
        ).json()["ok"]
        clock.add(days=2)
        w2 = (await c.post("/api/v1/workouts/start", headers=auth, json={"template_id": t["id"]})).json()
        assert w2["created"] and w2["workout"]["title"] == "Push A"
        (plan,) = w2["plan"]
        assert plan["exercise"]["id"] == bench["id"] and plan["last"][0]["weight_kg"] == 60
        last = (
            await c.get(
                f"/api/v1/workouts/exercises/{bench['id']}/last?exclude={w2['workout']['id']}", headers=auth
            )
        ).json()
        assert last["date"] == "2026-12-07" and len(last["sets"]) == 2
        h = (await c.get(f"/api/v1/workouts/exercises/{bench['id']}/history?range=all", headers=auth)).json()
        assert h["points"][0]["top_weight"] == 62.5
        assert (
            await c.get(f"/api/v1/workouts/exercises/{bench['id']}/history?range=9y", headers=auth)
        ).status_code == 400
        assert len((await c.get("/api/v1/workouts/weeks?range=4w", headers=auth)).json()["weeks"]) == 4
        lst = (await c.get("/api/v1/workouts/list", headers=auth)).json()["workouts"]
        assert lst[-1]["id"] == wid and lst[-1]["exercises"] == ["Bench press"]
        assert (await c.get(f"/api/v1/workouts/{wid}", headers=auth)).json()["sets"] == 2
        p = (
            await c.put("/api/v1/workouts/prefs", headers=auth, json={"unit": "lb", "share_partner": True})
        ).json()
        assert p == {"unit": "lb", "share_partner": True}
        assert (await c.put("/api/v1/workouts/prefs", headers=auth, json={"unit": "st"})).status_code == 400
        e = (
            await c.post(
                "/api/v1/workouts/exercises", headers=auth, json={"name": "Sled push", "kind": "weight"}
            )
        ).json()
        assert e["custom"] and svc.find_exercise("sled push").id == e["id"]
        assert (await c.delete(f"/api/v1/workouts/templates/{t['id']}", headers=auth)).json()["ok"]
        assert (await c.delete(f"/api/v1/workouts/{wid}", headers=auth)).json()["ok"]
        assert (await c.get(f"/api/v1/workouts/{wid}", headers=auth)).status_code == 404
        assert (await c.get("/api/v1/status", headers=auth)).json()["features"]["workouts"] is True


def test_empty_open_workout_is_not_a_session(svc):
    svc.start("Legs")
    assert svc.week()["sessions"] == 0 and svc.week_line() is None
    assert sum(w["sessions"] for w in svc.weeks("4w")) == 0
    svc.log_text("squat 5x5 @ 100")
    assert svc.week()["sessions"] == 1


# -- offline sync (the phone's local session) ------------------------------------------------------


async def test_sync_upserts_by_client_id_and_never_duplicates(api, svc, clock):
    app, auth = api
    bench = svc.find_exercise("bench press")
    hooks: list[dict] = []

    async def hook(s):
        hooks.append(s)

    svc.on_finish.append(hook)

    def row(cid, reps, at="2026-12-07T18:05:00"):
        return {"client_id": cid, "exercise_id": bench.id, "weight_kg": 60, "reps": reps, "done_at": at}

    body = {
        "client_id": "w-1",
        "started_at": "2026-12-07T18:00:00",
        "title": "Push",
        "sets": [
            row("s-1", 8),
            row("s-2", 8, "2026-12-07T18:08:00"),
            {"client_id": "s-bad", "exercise_id": 99999},
        ],
    }
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        r1 = (await c.post("/api/v1/workouts/sync", headers=auth, json=body)).json()
        r2 = (await c.post("/api/v1/workouts/sync", headers=auth, json=body)).json()  # a retried upload
        assert r1["created"] is True and r2["created"] is False
        assert r1["set_ids"] == r2["set_ids"] and r1["skipped"] == ["s-bad"]
        wid = r1["workout"]["id"]
        assert len(svc.store.sets_of(wid)) == 2 and len(svc.store.workouts()) == 1
        # the phone edits s-1 and deletes s-2 offline, then finishes: its version wins
        body["sets"] = [row("s-1", 10)]
        body["deleted"] = ["s-2"]
        body["finished_at"] = "2026-12-07T18:40:00"
        r3 = (await c.post("/api/v1/workouts/sync", headers=auth, json=body)).json()
        assert r3["finished_now"] is True and [s.reps for s in svc.store.sets_of(wid)] == [10]
        assert r3["workout"]["finished_at"] == "2026-12-07T18:40:00"
        r4 = (await c.post("/api/v1/workouts/sync", headers=auth, json=body)).json()
        assert r4["finished_now"] is False and len(hooks) == 1  # finish hooks run once
        assert (await c.post("/api/v1/workouts/sync", headers=auth, json={"sets": []})).status_code == 400


async def test_sync_keeps_server_sets_prs_and_template(api, svc, clock):
    app, auth = api
    bench = svc.find_exercise("bench press")
    svc.log_text("bench 3x5 @ 60")
    svc.finish()
    clock.add(days=2)
    at = "2026-12-09T18:05:00"
    a = {"client_id": "a", "exercise_id": bench.id, "weight_kg": 70, "reps": 5, "done_at": at}
    body = {"client_id": "w-2", "started_at": "2026-12-09T18:00:00", "sets": [a]}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        r = (await c.post("/api/v1/workouts/sync", headers=auth, json=body)).json()
        assert "weight" in r["prs"]["a"]  # confirms the phone's local badge
        wid = r["workout"]["id"]
        svc.log_text("bench 1x3 @ 50", workout_id=wid)  # logged by chat meanwhile
        body["finished_at"] = "2026-12-09T18:30:00"
        body["save_template"] = "Bench day"
        r = (await c.post("/api/v1/workouts/sync", headers=auth, json=body)).json()
        assert r["kept"] == 1 and len(svc.store.sets_of(wid)) == 2
        assert r["template"]["name"] == "Bench day"
        r = (await c.post("/api/v1/workouts/sync", headers=auth, json=body)).json()
        assert r["template"] is None and len(svc.store.templates()) == 1
        pack = (await c.get("/api/v1/workouts/offline", headers=auth)).json()
        assert pack["rest_seconds"] == 120 and pack["unit"] == "kg"
        assert pack["records"][str(bench.id)]["weight_kg"] == 70
        assert sorted(x["reps"] for x in pack["last"][str(bench.id)]) == [3, 5]
        assert any(e["key"] == "bench_press" for e in pack["exercises"])
        gone = {"client_id": "w-2", "discard": True}
        r = (await c.post("/api/v1/workouts/sync", headers=auth, json=gone)).json()
        assert r["deleted"] is True and svc.store.workout(wid) is None


async def test_sync_empty_finish_and_voice_client_id(api, svc):
    app, auth = api
    bench = svc.find_exercise("bench press")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        body = {"client_id": "w-3", "started_at": "2026-12-07T18:00:00", "finished_at": "2026-12-07T18:10:00"}
        r = (await c.post("/api/v1/workouts/sync", headers=auth, json=body)).json()
        assert r["deleted"] is True and r["empty"] is True and svc.store.workouts() == []
        w = (await c.post("/api/v1/workouts/sync", headers=auth, json={"client_id": "w-4"})).json()["workout"]
        voice = {"text": "3x8 @ 60 kg", "exercise_id": bench.id, "client_id": "v-1"}
        a = (await c.post(f"/api/v1/workouts/{w['id']}/log", headers=auth, json=voice)).json()
        b = (await c.post(f"/api/v1/workouts/{w['id']}/log", headers=auth, json=voice)).json()
        assert [x["id"] for x in a["sets"]] == [x["id"] for x in b["sets"]] and len(a["sets"]) == 3


def test_store_migrates_workout_client_id(tmp_path):
    import sqlite3

    p = tmp_path / "old.db"
    db = sqlite3.connect(p)
    db.execute(
        "CREATE TABLE workouts (id INTEGER PRIMARY KEY AUTOINCREMENT, started_at TEXT NOT NULL, "
        "finished_at TEXT, title TEXT NOT NULL DEFAULT '', template_id INTEGER, "
        "source TEXT NOT NULL DEFAULT '')"
    )
    db.commit()
    db.close()
    st = WorkoutStore(p)
    w = st.start("2026-12-07T18:00:00", client_id="x")
    assert st.workout_by_client("x").id == w.id
    st.close()


async def test_offline_custom_exercise_dedupes_by_client_id(api, svc):
    app, auth = api
    n = len(svc.store.exercises())
    body = {"name": "Zercher hold", "kind": "distance", "client_id": "ex-1"}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        r1 = (await c.post("/api/v1/workouts/exercises", headers=auth, json=body)).json()
        r2 = (await c.post("/api/v1/workouts/exercises", headers=auth, json=body)).json()  # queue replay
        assert r1["id"] == r2["id"] and "duplicate" not in r1 and r2["duplicate"] is True
        assert len(svc.store.exercises()) == n + 1
        bad = {**body, "client_id": ""}
        assert (await c.post("/api/v1/workouts/exercises", headers=auth, json=bad)).status_code == 400


async def test_sync_creates_offline_exercise_for_unknown_id(api, svc):
    app, auth = api
    row = {
        "client_id": "s-1", "exercise_id": -3, "reps": 8, "weight_kg": 80, "done_at": "2026-12-07T18:05:00",
        "exercise": {"name": "Cable fly", "kind": "weight", "client_id": "ex-9"},
    }  # fmt: skip
    body = {"client_id": "w-9", "started_at": "2026-12-07T18:00:00", "sets": [row]}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        r1 = (await c.post("/api/v1/workouts/sync", headers=auth, json=body)).json()
        r2 = (await c.post("/api/v1/workouts/sync", headers=auth, json=body)).json()
    assert r1["skipped"] == [] and r1["set_ids"] == r2["set_ids"]
    ex = svc.find_exercise("cable fly")
    assert ex is not None and [s.exercise_id for s in svc.store.sets_of(r1["workout"]["id"])] == [ex.id]
    assert sum(1 for e in svc.store.exercises() if e.name_en == "Cable fly") == 1


async def test_custom_exercise_muscle_equipment(api, svc):
    app, auth = api
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        url = "/api/v1/workouts/exercises"
        body = {"name": "Landmine press", "kind": "weight", "muscle": "shoulders", "equipment": "barbell"}
        e = (await c.post(url, headers=auth, json=body)).json()
        assert e["muscle"] == "shoulders" and e["equipment"] == "barbell"
        lst = (await c.get(url, headers=auth)).json()["exercises"]
        assert next(x for x in lst if x["id"] == e["id"])["muscle"] == "shoulders"
        assert all("muscle" in x and "equipment" in x for x in lst)
        plain = (await c.post(url, headers=auth, json={"name": "Plain one"})).json()
        assert plain["muscle"] == "" and plain["equipment"] == ""
        assert (await c.post(url, headers=auth, json={"name": "X1", "muscle": "pinky"})).status_code == 400
        assert (await c.post(url, headers=auth, json={"name": "X2", "equipment": "magic"})).status_code == 400
        row = {
            "client_id": "s-m", "exercise_id": -4, "reps": 10, "weight_kg": 20,
            "done_at": "2026-12-07T18:05:00",
            "exercise": {"name": "Cable curl x", "muscle": "biceps", "equipment": "bogus"},
        }  # fmt: skip
        sync = {"client_id": "w-m", "started_at": "2026-12-07T18:00:00", "sets": [row]}
        assert (await c.post("/api/v1/workouts/sync", headers=auth, json=sync)).status_code == 200
    ex = svc.find_exercise("cable curl x")
    assert ex.muscle == "biceps" and ex.equipment == ""


def test_store_migrates_old_exercises_table(tmp_path):
    import sqlite3

    p = tmp_path / "old.db"
    db = sqlite3.connect(p)
    db.executescript(
        "CREATE TABLE exercises (id INTEGER PRIMARY KEY AUTOINCREMENT, key TEXT NOT NULL UNIQUE, "
        "name_en TEXT NOT NULL, name_de TEXT NOT NULL, kind TEXT NOT NULL DEFAULT 'weight', "
        "aliases TEXT NOT NULL DEFAULT '[]', custom INTEGER NOT NULL DEFAULT 0);"
        "INSERT INTO exercises (key, name_en, name_de, kind, aliases, custom) "
        "VALUES ('custom_old', 'Old move', 'Alte Uebung', 'time', '[\"om\"]', 1);"
    )
    db.commit()
    db.close()
    for _ in range(2):  # second open: the migration is idempotent
        s = WorkoutStore(p)
        old = next(e for e in s.exercises() if e.key == "custom_old")
        assert (old.name_en, old.name_de, old.kind, old.aliases, old.custom) == (
            "Old move", "Alte Uebung", "time", ["om"], True,
        )  # fmt: skip
        assert old.muscle == "" and old.equipment == ""
        assert len(s.exercises()) > 5
        s.close()


async def test_start_and_finish_publish_events(tmp_path):
    from personal_claude_assistant.core import events as core_events

    bus = core_events.reset_bus()
    seen = []
    bus.subscribe("workouts.started", seen.append)
    bus.subscribe("workouts.finished", seen.append)
    svc = WorkoutService(WorkoutStore(tmp_path / "w.db"))
    w, created = svc.start("Push day", source="app")
    assert created
    svc.start()  # already open: no second event
    svc.log_text("bench press 60 x 8")
    summary = svc.finish()
    await svc.finished(summary)
    import asyncio

    await asyncio.sleep(0)
    await asyncio.sleep(0)
    assert [e.kind for e in seen] == ["started", "finished"]
    st, fin = seen
    assert st.title == "Push day" and st.source == "app" and st.workout_id == w.id
    assert fin.exercises == 1 and fin.sets == 1 and fin.finished_at and fin.minutes >= 0
    core_events.reset_bus()
