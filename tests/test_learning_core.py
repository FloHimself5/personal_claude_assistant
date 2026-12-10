from __future__ import annotations

from dataclasses import replace
from datetime import UTC, date, datetime, timedelta

import pytest

from personal_claude_assistant.learning import fsrs
from personal_claude_assistant.learning.immersion import ImmersionState, language_for, rescue_due
from personal_claude_assistant.learning.session import (
    NewItem,
    advance_new_item,
    build_session,
    finish_session,
    goal_progress,
    review_card,
    xp_for,
)
from personal_claude_assistant.learning.store import LearningStore
from personal_claude_assistant.learning.streak import (
    StreakState,
    evaluate,
    local_day,
    register_activity,
)

NOW = datetime(2026, 12, 10, 10, 0, tzinfo=UTC)
D = date(2026, 12, 10)


@pytest.fixture
def store():
    s = LearningStore()
    yield s
    s.close()


def test_fsrs_first_review_intervals_monotonic():
    c = fsrs.MemState()
    due = fsrs.preview(c, NOW)
    assert due[1] < due[2] <= due[3] <= due[4]
    assert (due[1] - NOW) == fsrs.AGAIN_DELAY


def test_fsrs_stability_grows_and_lapse_shrinks():
    c = fsrs.review(fsrs.MemState(), fsrs.GOOD, NOW)
    t = c.due
    c2 = fsrs.review(c, fsrs.GOOD, t)
    assert c2.stability > c.stability and c2.due - t > c.due - NOW
    d = fsrs.preview(c2, c2.due)
    assert d[2] <= d[3] <= d[4]
    lapsed = fsrs.review(c2, fsrs.AGAIN, c2.due)
    assert lapsed.stability < c2.stability and lapsed.lapses == 1 and lapsed.state == fsrs.LEARNING


def test_retrievability():
    assert fsrs.retrievability(0, 5) == pytest.approx(1.0)
    s = 4.0
    assert fsrs.retrievability(fsrs.interval_days(s), s) == pytest.approx(0.9, abs=0.05)
    assert fsrs.retrievability(10, s) < fsrs.retrievability(2, s)
    with pytest.raises(ValueError):
        fsrs.review(fsrs.MemState(), 7, NOW)


def test_session_due_first_cap_and_new_item(store):
    for i in range(5):
        store.add_card(f"mot{i}", f"Wort{i}", now=NOW - timedelta(days=1))
    assert store.add_card("mot0", "dup", now=NOW) is None
    assert build_session(store, NOW).new_item == NewItem("card", 1)
    for cid in (1, 2, 3):
        review_card(store, cid, fsrs.GOOD, NOW - timedelta(days=30), D)
    plan = build_session(store, NOW, cap=2)
    assert len(plan.due) == 2 and plan.due_total == 3
    assert all(c.mem.state != fsrs.NEW for c in plan.due)


def test_session_path_then_stories(store):
    path, stories = ["u1.s1", "u1.s2"], ["story-a"]
    assert build_session(store, NOW, path=path, stories=stories).new_item == NewItem("lesson", "u1.s1")
    advance_new_item(store, NewItem("lesson", "u1.s1"))
    advance_new_item(store, NewItem("lesson", "u1.s2"))
    item = build_session(store, NOW, path=path, stories=stories).new_item
    assert item == NewItem("story", "story-a")
    advance_new_item(store, item)
    assert build_session(store, NOW, path=path, stories=stories).new_item is None


def test_xp_counts_recall_and_minutes_not_taps():
    assert xp_for(0, 0) == 0
    assert xp_for(5, 3) == 13
    assert xp_for(5, 3) > xp_for(1, 3)


def test_finish_session_goal_streak_and_rescue(store):
    store.update_settings(daily_goal_min=10, rescue_active_until=NOW + timedelta(hours=8))
    r = finish_session(store, day=D, minutes=3, ratings=[3, 1, 4])
    assert r.xp == 2 * 2 + 3 and r.goal_progress == pytest.approx(0.3)
    assert r.streak.current == 0 and not r.rescue_cleared  # under 5 minutes
    r = finish_session(store, day=D, minutes=4)
    assert r.streak.current == 1 and r.rescue_cleared
    assert store.get_settings().rescue_active_until is None
    assert goal_progress(store, D) == pytest.approx(0.7)
    assert finish_session(store, day=D, minutes=5).goal_progress == 1.0
    assert store.get_streak().current == 1  # same day: no double count


def test_streak_basic_freeze_earn_and_loss():
    s = StreakState()
    for i in range(7):
        s = register_activity(s, D + timedelta(days=i))
    assert (s.current, s.freezes) == (7, 1)
    for i in range(7, 21):
        s = register_activity(s, D + timedelta(days=i))
    assert (s.current, s.best, s.freezes) == (21, 21, 2)  # capped at 2
    last = s.last_day
    s = register_activity(s, last + timedelta(days=2))  # one missed day, freeze used
    assert s.current == 22 and s.freezes == 1
    s = register_activity(s, s.last_day + timedelta(days=4))  # 3 missed, 1 freeze: broken
    assert s.current == 1 and s.best == 22 and s.freezes == 0


def test_streak_auto_freeze_excused_and_evaluate():
    s = register_activity(StreakState(), D)
    excused = {D + timedelta(days=1), D + timedelta(days=2)}
    s2 = register_activity(s, D + timedelta(days=3), excused)
    assert s2.current == 2 and s2.freezes == 0
    s3 = evaluate(s, D + timedelta(days=3))  # today open, yesterday missed
    assert s3.current == 0
    assert evaluate(s, D + timedelta(days=1)).current == 1  # today still open


def test_local_day_boundary():
    from zoneinfo import ZoneInfo

    late = datetime(2026, 12, 10, 23, 30, tzinfo=UTC)
    assert local_day(late, ZoneInfo("Europe/Berlin")) == date(2026, 12, 11)
    assert local_day(late, ZoneInfo("UTC")) == date(2026, 12, 10)


def test_settings_roundtrip_and_validation(store):
    s = store.update_settings(surfaces=["chat", "voice"], french_days=[1, 3], full_switch=True)
    assert s.surfaces == ["chat", "voice"] and s.immersion().full_switch
    with pytest.raises(ValueError):
        store.update_settings(surfaces=["fax"])
    with pytest.raises(ValueError):
        store.update_settings(french_days=[7])
    with pytest.raises(KeyError):
        store.update_settings(nope=1)
    store.set_level("speak", "A2")
    assert store.get_levels()["speak"] == "A2" and store.get_levels()["read"] == "A1"
    store.add_known_words(["Brot"])
    assert "brot" in store.known_words()


WED = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)  # weekday 2
FR = frozenset({"chat"})
ONE = timedelta(hours=1)
ALL = frozenset({"chat", "briefing", "notifications", "widgets", "voice"})


@pytest.mark.parametrize(
    ("surface", "state", "now", "lang", "reason"),
    [
        ("chat", ImmersionState(), WED, "de", "surface_off"),
        ("chat", ImmersionState(surfaces=ALL), WED, "de", "default"),
        ("chat", ImmersionState(surfaces=ALL, french_days=frozenset({2})), WED, "fr", "french_day"),
        ("chat", ImmersionState(surfaces=ALL, french_days=frozenset({3})), WED, "de", "default"),
        ("voice", ImmersionState(surfaces=FR, french_days=frozenset({2})), WED, "de", "surface_off"),
        ("voice", ImmersionState(full_switch=True), WED, "fr", "full_switch"),
        ("chat", ImmersionState(surfaces=ALL, rescue_active_until=WED + ONE), WED, "fr", "rescue"),
        ("chat", ImmersionState(surfaces=ALL, rescue_active_until=WED - ONE), WED, "de", "default"),
    ],
)  # fmt: skip
def test_immersion_table(surface, state, now, lang, reason):
    d = language_for(surface, now, state)
    assert (d.language, d.reason, d.bilingual) == (lang, reason, False)


@pytest.mark.parametrize("surface", ["warning", "approval", "money", "health"])
@pytest.mark.parametrize("full", [False, True])
def test_immersion_safety_always_german_bilingual(surface, full):
    st = ImmersionState(surfaces=ALL, french_days=frozenset({2}), full_switch=full,
                        rescue_active_until=WED + timedelta(hours=3))  # fmt: skip
    d = language_for(surface, WED, st)
    assert (d.language, d.bilingual, d.reason) == ("de", True, "safety")


def test_rescue_due():
    evening = datetime(2026, 12, 9, 19, 30, tzinfo=UTC)
    st = ImmersionState(rescue_switch=True, enabled_on=date(2026, 12, 1))
    assert rescue_due(evening, st, 0)
    assert not rescue_due(evening, replace(st, enabled_on=evening.date()), 0)  # first day
    assert not rescue_due(evening, replace(st, recent_session=False), 0)
    assert not rescue_due(evening, replace(st, paused_until=evening + timedelta(hours=4)), 0)
    assert not rescue_due(evening, st, 5)
    assert not rescue_due(evening.replace(hour=15), st, 0)
    assert not rescue_due(evening, ImmersionState(), 0)
    assert not rescue_due(evening, ImmersionState(rescue_switch=True, full_switch=True), 0)
