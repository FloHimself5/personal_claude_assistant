"""Progression rules: pure vectors (linear, double, none; bodyweight/time; deload; rounding)."""

import pytest

from personal_claude_assistant.workouts.plan import normalize_item, normalize_rule, upgrade_item
from personal_claude_assistant.workouts.progression import Done, Planned, Rule, propose, round_to_step


def plan(n=3, reps=8, kg=60.0):
    return [Planned(reps, kg) for _ in range(n)]


def done(reps, kg=60.0, target=None):
    return [Done(r, kg, target) for r in reps]


LINEAR = Rule("linear", step_kg=2.5, deload_after=3, deload_pct=10)


@pytest.mark.parametrize(
    "x,step,want",
    [(61.2, 2.5, 60.0), (61.3, 2.5, 62.5), (46.0, 1.25, 46.25), (0.4, 2.5, 0.0), (100, 5, 100)],
)
def test_round_to_step(x, step, want):
    assert round_to_step(x, step) == want


def test_none_rule_repeats_last_time():
    out = propose("weight", Rule(), plan(), done([8, 8, 8]))
    assert out.action == "none" and out.sets == plan() and out.fails == 0


@pytest.mark.parametrize("kind", ["bodyweight", "time", "distance"])
@pytest.mark.parametrize("rule", [LINEAR, Rule("double", rep_min=8, rep_max=12)])
def test_non_weight_exercises_never_get_proposals(kind, rule):
    out = propose(kind, rule, [Planned(10, None)], [Done(10, None)])
    assert out.action == "none" and out.sets == [Planned(10, None)]


def test_linear_adds_step_when_all_reps_done():
    out = propose("weight", LINEAR, plan(), done([8, 8, 8]))
    assert out.action == "increase" and [s.weight_kg for s in out.sets] == [62.5] * 3
    assert [s.reps for s in out.sets] == [8, 8, 8] and out.fails == 0


def test_linear_more_reps_than_planned_still_counts():
    assert propose("weight", LINEAR, plan(), done([9, 8, 10])).action == "increase"


def test_linear_uses_logged_target_over_template_reps():
    # the set was planned with 6 reps (target logged on the set): 6 done is a success
    out = propose("weight", LINEAR, plan(reps=8), done([6, 6, 6], target=6))
    assert out.action == "increase"


def test_linear_miss_counts_and_keeps_weight():
    out = propose("weight", LINEAR, plan(), done([8, 8, 6]))
    assert out.action == "miss" and out.fails == 1
    assert [s.weight_kg for s in out.sets] == [60.0] * 3


def test_linear_fewer_sets_than_planned_is_a_miss():
    assert propose("weight", LINEAR, plan(), done([8, 8])).action == "miss"


def test_linear_lighter_than_planned_is_a_miss():
    assert propose("weight", LINEAR, plan(), done([8, 8, 8], kg=55.0)).action == "miss"


def test_linear_deload_after_n_misses_and_reset():
    rule = Rule("linear", step_kg=2.5, deload_after=3, deload_pct=10, fails=2)
    out = propose("weight", rule, plan(kg=100.0), done([5, 5, 5], kg=100.0))
    assert out.action == "deload" and out.fails == 0
    assert [s.weight_kg for s in out.sets] == [90.0] * 3  # 90 is on the 2.5 grid


def test_linear_deload_rounds_to_the_step():
    rule = Rule("linear", step_kg=2.5, deload_after=1, deload_pct=10)
    out = propose("weight", rule, [Planned(5, 62.5)], [Done(3, 62.5)])
    assert out.sets[0].weight_kg == 57.5  # 56.25 -> nearest 2.5 = 57.5


def test_linear_success_resets_fails():
    rule = Rule("linear", fails=2)
    assert propose("weight", rule, plan(), done([8, 8, 8])).fails == 0


def test_linear_custom_step_and_rows_without_weight_use_the_lifted_weight():
    out = propose("weight", Rule("linear", step_kg=1.25), [Planned(5, None)], [Done(5, 40.0)])
    assert out.sets[0].weight_kg == 41.25


def test_linear_per_set_rows_all_move():
    p = [Planned(8, 50.0), Planned(6, 60.0)]
    out = propose("weight", LINEAR, p, [Done(8, 50.0), Done(6, 60.0)])
    assert [s.weight_kg for s in out.sets] == [52.5, 62.5]


def test_skipped_exercise_changes_nothing_and_is_no_miss():
    rule = Rule("linear", fails=1)
    out = propose("weight", rule, plan(), [])
    assert out.action == "skipped" and out.fails == 1 and out.sets == plan()


DOUBLE = Rule("double", step_kg=2.5, rep_min=8, rep_max=12)


def test_double_all_at_top_adds_weight_and_resets_reps():
    out = propose("weight", DOUBLE, plan(reps=12), done([12, 12, 13]))
    assert out.action == "increase"
    assert [(s.weight_kg, s.reps) for s in out.sets] == [(62.5, 8)] * 3


def test_double_otherwise_each_set_goes_one_up_capped_at_top():
    out = propose("weight", DOUBLE, plan(reps=8), done([10, 9, 12]))
    assert out.action == "reps" and [s.reps for s in out.sets] == [11, 10, 12]
    assert all(s.weight_kg == 60.0 for s in out.sets)


def test_double_never_below_range_start():
    out = propose("weight", DOUBLE, plan(reps=8), done([4, 5, 6]))
    assert [s.reps for s in out.sets] == [8, 8, 8] and out.action == "hold"


def test_double_missing_set_keeps_planned_reps_plus_one():
    out = propose("weight", DOUBLE, plan(reps=8), done([9]))
    assert [s.reps for s in out.sets] == [10, 9, 9]


def test_double_without_rep_range_falls_back_to_plan_reps():
    out = propose("weight", Rule("double"), plan(reps=10), done([10, 10, 10]))
    assert out.action == "increase" and out.sets[0].reps == 10


# -- plan.py: validation and the v1 upgrade --------------------------------------------------------


def test_upgrade_v1_item_is_additive():
    v1 = {"exercise_id": 3, "sets": [{"weight_kg": 60, "reps": 8, "seconds": None, "metres": None}]}
    up = upgrade_item(v1)
    assert up["rule"] == {"kind": "none"} and up["superset"] is None and up["note"] == ""
    assert up["sets"][0] == {"type": "working", "weight_kg": 60, "reps": 8, "seconds": None, "metres": None}
    assert v1["sets"][0].get("type") is None  # the stored doc is not touched


def test_normalize_rules():
    assert normalize_rule(None) == {"kind": "none"}
    lin = normalize_rule({"kind": "linear"})
    assert lin["step_kg"] == 2.5 and lin["deload_after"] == 3 and lin["deload_pct"] == 10
    assert normalize_rule({"kind": "double", "rep_min": 8, "rep_max": 12})["rep_max"] == 12
    for bad in ({"kind": "wat"}, {"kind": "double"}, {"kind": "double", "rep_min": 9, "rep_max": 8}, "x"):
        with pytest.raises(ValueError):
            normalize_rule(bad)


def test_normalize_item_shorthand_and_limits():
    it = normalize_item(
        {"exercise_id": 1, "sets": [{"count": 3, "reps": 8, "weight_kg": 60}], "superset": "A"}
    )
    assert len(it["sets"]) == 3 and it["superset"] == "A" and it["rule"] == {"kind": "none"}
    for bad in (
        {"sets": []},
        {"exercise_id": 1, "sets": [{"reps": -1}]},
        {"exercise_id": 1, "sets": [{"type": "bogus", "reps": 1}]},
        {"exercise_id": 1, "superset": "x" * 40},
        {"exercise_id": 1, "sets": [{"count": 30, "reps": 1}]},
        {"exercise_id": [1]},
    ):
        with pytest.raises(ValueError):
            normalize_item(bad)
    with pytest.raises(ValueError):
        normalize_item({"exercise_id": 5}, known={1})
