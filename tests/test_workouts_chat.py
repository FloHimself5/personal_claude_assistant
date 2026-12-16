"""Chat hook: plan fill, progress line, corrections, finish card, apply, briefing line."""

from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
from fakes import FakeChannel

from personal_claude_assistant.core.actions import ActionRegistry, set_registry
from personal_claude_assistant.workouts.cards import register_undo
from personal_claude_assistant.workouts.chatplan import next_up, next_up_line
from personal_claude_assistant.workouts.feature import WorkoutsFeature
from personal_claude_assistant.workouts.service import WorkoutService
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


@pytest.fixture(autouse=True)
def registry():
    set_registry(ActionRegistry())
    yield
    set_registry(None)


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def svc(tmp_path, clock):
    return WorkoutService(WorkoutStore(tmp_path / "workouts.db"), clock=clock)


@pytest.fixture
def push(svc):
    bench = svc.find_exercise("bench press").id
    squat = svc.find_exercise("squat").id
    t, _ = svc.create_template(
        "Push Day",
        [
            {
                "exercise_id": bench,
                "sets": [{"count": 3, "reps": 8, "weight_kg": 60}],
                "rule": {"kind": "linear"},
            },
            {"exercise_id": squat, "sets": [{"count": 2, "reps": 5, "weight_kg": 100}], "superset": "A"},
        ],
    )
    return t


def tools_for(svc, ch=None):
    ch = ch or FakeChannel()
    register_undo(svc, {"fake": ch})
    return ch, {t.name: t for t in workout_tools(svc, ch, "c1")}


async def call(tools, name, **a):
    return (await tools[name].handler(a))["content"][0]["text"]


async def test_start_by_type_returns_plan_and_log_fills_planned_rows(svc, push):
    ch, tools = tools_for(svc)
    out = await call(tools, "workout_start", template="push day")
    assert "Plan:" in out and "Bench press" in out and "Squat" in out
    out = await call(tools, "workout_log", text="bench 60x8, 60x8")
    assert "2/3 sets done, next: 8 × 60 kg" in out or "2/3 sets done, next:" in out
    rows = [s for s in svc.store.all_sets() if s.reps == 8]
    assert [(s.target_reps, s.target_weight) for s in rows] == [(8, 60), (8, 60)]
    out = await call(tools, "workout_log", text="3 Sätze à 8 mit 55 kg Bankdrücken", lang="de")
    sets = svc.store.all_sets()
    assert sets[2].target_reps == 8 and sets[3].target_reps is None  # 3rd fills plan, 4th+ appended
    assert len(sets) == 5 and "5/3 Sätze erledigt" in out and "als Nächstes: " in out
    out = await call(tools, "workout_log", text="squat 2x5 @ 100")
    assert "2/2" in out and "plan complete" in out
    assert {s.superset for s in svc.store.all_sets() if s.exercise_id != sets[0].exercise_id} == {"A"}


async def test_free_workout_stays_free_and_fast_path_unchanged(svc, push):
    _, tools = tools_for(svc)
    out = await call(tools, "workout_log", text="Bankdrücken 3x8 mit 60")
    w = svc.active()
    assert w.template_id is None and "sets done" not in out
    assert all(s.target_reps is None for s in svc.store.all_sets())


async def test_correction_of_last_set(svc, push):
    _, tools = tools_for(svc)
    await call(tools, "workout_start", template="Push Day")
    await call(tools, "workout_log", text="bench 60x8, 60x8, 60x6")
    out = await call(tools, "workout_log", fix_weight=55)
    assert "Corrected last set" in out and "55" in out
    assert [s.weight_kg for s in svc.store.all_sets()] == [60, 60, 55]
    out = await call(tools, "workout_log", fix_reps=5, exercise="bench")
    assert svc.store.all_sets()[-1].reps == 5
    svc.finish()
    assert "no open workout" in await call(tools, "workout_log", fix_weight=50)


async def test_finish_posts_proposals_card_and_apply_by_chat(svc, push, clock):
    ch, tools = tools_for(svc)
    await call(tools, "workout_start", template="Push Day")
    await call(tools, "workout_log", text="bench 3x8 @ 60")
    out = await call(tools, "workout_finish")
    assert "Proposed next targets" in out and "62.5" in out
    text, labels, card, _ = ch.actions[-1]
    assert labels == ["apply", "skip"] and card.kind == "list"
    assert card.rows[0].text.startswith("✓ Bench press") and [b.key for b in card.buttons] == [
        "apply",
        "skip",
    ]
    await ch.on_action("apply")
    t = svc.store.template(push.id)
    assert t.rev == 2 and t.items[0]["sets"][0]["weight_kg"] == 62.5
    assert "Nothing" in await call(tools, "workout_apply")  # idempotent


async def test_apply_only_named_exercise_and_skip_keeps_template(svc, push):
    ch, tools = tools_for(svc)
    await call(tools, "workout_start", template="Push Day")
    await call(tools, "workout_log", text="bench 3x8 @ 60")
    await call(tools, "workout_finish")
    await ch.on_action("skip")
    assert svc.store.template(push.id).rev == 1
    out = await call(tools, "workout_apply", exercises="bench")
    assert out.startswith("Applied: Bench press")
    assert svc.store.template(push.id).rev == 2


async def test_apply_without_proposals_is_an_error(svc):
    _, tools = tools_for(svc)
    assert (await call(tools, "workout_apply")).startswith("Error")


def test_next_up_rotation_and_briefing_line(svc, push, clock):
    pull, _ = svc.create_template("Pull Day", [])
    today = clock.t.date()
    assert next_up_line(svc, today) == "🏋 Next up: Push Day"
    w, _ = svc.start(template_id=push.id)
    svc.log_text("bench 3x8 @ 60")
    svc.finish()
    assert next_up_line(svc, today) is None  # trained today
    later = (clock.t + timedelta(days=2)).date()
    assert next_up(svc, later)["name"] == "Pull Day"
    assert next_up_line(svc, later) == "🏋 Next up: Pull Day"


def test_next_up_names_last_done_days(svc, push, clock):
    svc.start(template_id=push.id)
    svc.log_text("bench 3x8 @ 60")
    svc.finish()
    # only one type: rotation returns to it
    later = (clock.t + timedelta(days=3)).date()
    assert next_up_line(svc, later) == "🏋 Next up: Push Day (last done 3 days ago)"


async def test_briefing_collector_is_config_gated(svc, push, clock):
    from personal_claude_assistant.config import WorkoutsConfig
    from personal_claude_assistant.routines.collectors import KINDS

    f = WorkoutsFeature()
    f.svc, f.cfg = svc, WorkoutsConfig(briefing_line=True, weekly_line=False)
    cols = f.collectors()
    assert "training_next" in cols and "training_next" in KINDS["briefing"]
    ctx = SimpleNamespace(now=clock.t)
    assert await cols["training_next"](ctx, "briefing") == ["🏋 Next up: Push Day"]
    assert await cols["training_next"](ctx, "weekly") is None
    f.cfg = WorkoutsConfig(briefing_line=False, weekly_line=False)
    assert "training_next" not in f.collectors()
    KINDS["briefing"].remove("training_next")


async def test_command_finish_lists_proposals(svc, push):
    f = WorkoutsFeature()
    f.svc = svc
    svc.start(template_id=push.id)
    svc.log_text("bench 3x8 @ 60")
    out = await f.commands()["workout"](SimpleNamespace(), "finish")
    assert "Next time" in out and "62.5" in out


def test_parse_weight_x_reps_list():
    from personal_claude_assistant.workouts.parse import parse

    p = parse("bench 60x8, 60x8, 55x6")
    assert p.exercise == "bench" and [(s.weight_kg, s.reps) for s in p.sets] == [(60, 8), (60, 8), (55, 6)]
    q = parse("Bankdrücken 60 kg x 8 und 57,5 kg x 6")
    assert [(s.weight_kg, s.reps) for s in q.sets] == [(60, 8), (57.5, 6)]
    assert parse("20x8x3x2") is None


def test_briefing_health_section_carries_next_up_line():
    from personal_claude_assistant.routines.brief_sections import build

    secs = build({"training_next": ["🏋 Next up: Push Day"]}, datetime(2026, 12, 8, 8, 0))
    assert any("Next up: Push Day" in ln for s in secs for ln in s.lines)
