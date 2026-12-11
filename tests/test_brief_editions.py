"""brief2 phase 2/3: wake delivery, commute anchor + nudge, Today hero data, editions, evening shutdown."""

from __future__ import annotations

from datetime import date, datetime, timedelta

import pytest
from test_brief import TUE, Agent, Cal, Chan, ev, service

from personal_claude_assistant.calendar_g.client import Event
from personal_claude_assistant.config import BriefingConfig, RoutinesConfig
from personal_claude_assistant.routines import brief_editions as ed
from personal_claude_assistant.routines import brief_service, collectors
from personal_claude_assistant.routines import brief_timing as timing
from personal_claude_assistant.routines.brief import build_brief
from personal_claude_assistant.routines.brief_prefs import BriefPrefs
from personal_claude_assistant.routines.collectors import REGISTRY, closing

MON = datetime(2026, 3, 9, 8, 0)


def cfg_for(**brief) -> RoutinesConfig:
    return RoutinesConfig(briefing={"style": "brief2", **brief}, news={"enabled": False})


def clocked(tmp_path, now, cal=None, **brief):
    """Service whose clock is `box[0]`."""
    svc, chan = service(tmp_path, "brief2", cal, cfg_for(**brief))
    box = [now]
    svc._now = lambda: box[0]
    return svc, chan, box


# --- timing (pure) ---


def test_window_and_anchor_and_nudge_text():
    cfg = BriefingConfig(style="brief2", commute_anchor=True)
    assert timing.in_window(cfg, datetime(2026, 3, 10, 6, 0)) and not timing.in_window(
        cfg, datetime(2026, 3, 10, 4, 59)
    )
    assert not timing.in_window(cfg, datetime(2026, 3, 10, 10, 31))
    tue = datetime(2026, 3, 10, 5, 30)
    assert timing.anchor_time(cfg, tue, {"time": "08:20"}) == datetime(2026, 3, 10, 7, 35)
    assert timing.anchor_time(cfg, tue, {"time": "05:30"}) == datetime(
        2026, 3, 10, 5, 0
    )  # never before the window
    assert timing.anchor_time(cfg, datetime(2026, 3, 14, 5, 0), {"time": "08:20"}) is None  # weekend
    assert (
        timing.anchor_time(BriefingConfig(style="brief2"), tue, {"time": "08:20"}) is None
    )  # off by default
    now = datetime(2026, 3, 10, 8, 10)
    assert timing.nudge_text("08:20", "08:24", "train", now) == "Leave in 14 min (08:24): train +4"
    assert timing.nudge_text("08:20", "08:20", "train", now) is None
    assert timing.nudge_text("08:20", "08:05", "train", now) is None  # already passed
    with pytest.raises(ValueError):
        BriefingConfig(wake_window="5-10")


def test_config_latest_times():
    c = BriefingConfig(weekdays="08:00", weekends="10:00", latest_weekends="11:30")
    assert (c.latest(1), c.latest(6)) == ("08:00", "11:30")


# --- B11: wake ---


async def test_wake_delivers_once_inside_the_window(tmp_path):
    svc, chan, box = clocked(tmp_path, TUE)
    with pytest.raises(ValueError):
        svc.wake("coffee")
    box[0] = TUE.replace(hour=4, minute=30)
    assert svc.wake("first_unlock") == {"ok": True, "delivered": False, "why": "outside_window"}
    box[0] = TUE.replace(hour=6, minute=40)
    assert svc.wake("alarm_dismissed")["delivered"] is True
    assert svc.wake("first_unlock") == {"ok": True, "delivered": False, "why": "already_delivered"}
    await svc.drain()
    assert len(chan.cards) == 1 and chan.cards[0].title.startswith("Good morning")
    await svc._brief2()  # the fallback time arrives later: skipped
    assert len(chan.cards) == 1
    assert svc.day_state.get(TUE.date()).delivered == "alarm_dismissed"


async def test_prepared_facts_are_held_and_time_critical_ones_refreshed(tmp_path, monkeypatch):
    svc, chan, box = clocked(tmp_path, TUE.replace(hour=5, minute=30))
    calls: list[tuple[str, ...] | None] = []
    real = brief_service.collect

    async def spy(kind, ctx, extra=(), skip=(), only=None):
        calls.append(only)
        out = await real(kind, ctx, extra=extra, skip=skip, only=only)
        if only is None:
            out["football"] = ["FC Test 2–1 (Sat)"]  # a "heavy" fact, collected at 05:30 only
            out["leave"] = {"time": "08:00", "via": "train"}
        return out

    monkeypatch.setattr(brief_service, "collect", spy)
    await svc._prepare()
    assert svc.day_state.get(TUE.date()).prepared and svc.day_state.get(TUE.date()).leave["time"] == "08:00"
    await svc._prepare()  # once
    assert calls == [None]
    box[0] = TUE.replace(hour=6, minute=45)
    svc.wake("sleep_end")
    await svc.drain()
    assert calls[1] == collectors.BRIEF2_FRESH  # only the time-critical / overnight facts again
    assert "FC Test" in "\n".join(chan.sent[-1].splitlines()) or any(
        "Football" in s.heading or "FC Test" in "".join(s.lines) for s in chan.cards[-1].sections
    )


async def test_fallback_time_delivers_when_no_wake_event(tmp_path):
    svc, chan, box = clocked(tmp_path, TUE)
    svc.tick(TUE)  # 08:00 weekday slot
    await svc.drain()
    assert len(chan.cards) == 1 and svc.day_state.get(TUE.date()).delivered == "latest"
    names = {b.key for b in svc.builtins()}
    assert "briefing_prepare" in names
    off, _ = clocked(tmp_path, TUE, wake_delivery=False)[:2]
    assert "briefing_prepare" not in {b.key for b in off.builtins()}


# --- B12: commute anchor + nudge ---


async def test_commute_anchor_delivers_early_then_one_nudge_on_change(tmp_path, monkeypatch):
    svc, chan, box = clocked(tmp_path, TUE.replace(hour=6), commute_anchor=True)
    leave = {"time": "08:20", "via": "train"}

    async def fake_leave(ctx, kind):
        return dict(leave)

    monkeypatch.setitem(REGISTRY, "leave", fake_leave)
    await svc._prepare()
    box[0] = TUE.replace(hour=7, minute=30)
    svc.tick(box[0])
    await svc.drain()
    assert not chan.cards  # 07:30 < 08:20 - 45 = 07:35
    box[0] = TUE.replace(hour=7, minute=36)
    svc.tick(box[0])
    await svc.drain()
    assert len(chan.cards) == 1 and svc.day_state.get(TUE.date()).delivered == "commute"
    assert svc.day_state.get(TUE.date()).leave_at_brief == "08:20"
    # unchanged leave-by: no nudge
    box[0] = TUE.replace(hour=8, minute=10)
    svc.tick(box[0])
    await svc.drain()
    assert len(chan.sent) == 1
    # the train slipped: ONE nudge, 10 minutes before
    leave["time"] = "08:24"
    box[0] = TUE.replace(hour=8, minute=14)
    svc.tick(box[0])
    await svc.drain()
    assert chan.sent[-1] == "Leave in 10 min (08:24): train +4"
    box[0] = TUE.replace(hour=8, minute=16)
    svc.tick(box[0])
    await svc.drain()
    assert len(chan.sent) == 2  # only one


async def test_a_wake_before_the_anchor_wins(tmp_path):
    svc, chan, box = clocked(tmp_path, TUE.replace(hour=6, minute=10), commute_anchor=True)
    svc.wake("first_unlock")
    await svc.drain()
    assert svc.day_state.get(TUE.date()).delivered == "first_unlock"


# --- B04: the Today hero ---


async def test_hero_has_leads_sections_why_and_live_leave(tmp_path, monkeypatch):
    svc, chan, box = clocked(tmp_path, TUE, Cal())

    async def fake_leave(ctx, kind):
        return {"time": "08:09", "via": "train"}

    async def first(ctx, kind):
        return {"time": "08:05", "via": "train"}

    monkeypatch.setitem(REGISTRY, "leave", first)
    await svc.run_now("briefing")
    hero = await svc.briefing_hero()
    assert hero["leads"][0]["kind"] == "shape" and hero["leads"][0]["until"] == "08:05"
    assert hero["items"] == [x["text"] for x in hero["leads"]][: len(hero["items"])]
    assert all(s["why"] for s in hero["sections"]) and hero["delivered"]
    assert "leave_live" not in hero
    monkeypatch.setitem(REGISTRY, "leave", fake_leave)
    live = (await svc.briefing_hero(refresh=True))["leave_live"]
    assert live["time"] == "08:09" and live["delay_min"] == 4
    assert svc.set_tomorrow("call the bank") == "2026-03-11"
    assert (await svc.briefing_hero())["tomorrow"] == "call the bank"


# --- fix-ups: closing line + jokes ---------------------------------------------------------------------


async def test_closing_collector_uses_the_jokes_service_and_us_countdown():
    class Jokes:
        def closing_joke(self):
            return "Remember when… the ferry left without us"

    class Us:
        def countdowns(self, today, horizon):
            return [{"days": 12}]

        @staticmethod
        def countdown_line(c):
            return f"Holiday in {c['days']} days"

    ctx = type("C", (), {"extra": {"jokes": Jokes(), "us": Us()}, "now": TUE})()
    out = await closing(ctx, "briefing")
    assert out == {"countdown": "Holiday in 12 days", "joke": "Remember when… the ferry left without us"}


# --- B51 Monday edition ---


def test_week_shape_free_and_shared_evenings():
    d = lambda n: date(2026, 3, 9 + n)  # noqa: E731
    days = {
        d(0): [ev("a", "09:00", "17:00", "work")],
        d(1): [ev("b", "10:00", "11:00"), ev("c", "19:00", "21:00")],
        d(2): [],
        d(3): [ev("d", "09:00", "10:00")],
        d(4): [],
    }
    lines = ed.week_shape(days)
    assert lines[0] == "Mon busy · Tue light · Wed free · Thu light · Fri free"
    assert lines[1] == "Free evenings: Mon, Wed, Thu, Fri"
    both = ed.week_shape(days, {d(0): [ev("x", "18:30", "20:00")], d(2): []})[2]
    assert both == "Both free: Wed, Thu, Fri"


async def test_monday_edition_asks_for_goals_once_and_goals_feed_the_one_thing(tmp_path):
    svc, chan, box = clocked(tmp_path, MON, Cal())
    svc.base_ctx.todos.add("Plan the offsite")
    svc.base_ctx.todos.add("Renew passport")
    await svc.run_now("briefing")
    week = next(s for s in chan.cards[-1].sections if s.key == "week")
    assert week.lines[0].startswith("Mon ") and any(x.startswith("Free evenings") for x in week.lines)
    assert "Goal: Plan the offsite" in chan.actions
    await chan.on_action("Goal: Plan the offsite")
    assert svc.prefs.goals(MON.date()) == ["Plan the offsite"]
    chan.actions = {}
    await svc.run_now("briefing")  # asked once: no goal buttons again
    assert not any(k.startswith("Goal:") for k in chan.actions)
    week = next(s for s in chan.cards[-1].sections if s.key == "week")
    assert "Goals: Plan the offsite" in week.lines
    from personal_claude_assistant.routines.brief import candidates

    assert candidates({}, None, ["Plan the offsite"])[0]["kind"] == "goal"
    tue = datetime(2026, 3, 10, 8, 0)
    assert svc.prefs.goals(tue.date()) == ["Plan the offsite"]  # the week's goals last all week
    assert svc.prefs.goals(date(2026, 3, 16)) == []


# --- B52 travel day ---


def test_travel_mode_triggers():
    day = date(2026, 3, 10)
    assert (
        ed.travel_mode([ev("Flight to Rome", "09:00", "11:00", "travel")], [], [], day)["reason"]
        == "calendar"
    )
    trip = {"kind": "trip", "name": "Italy", "start": "2026-03-08", "end": "2026-03-12"}
    assert ed.travel_mode([], [trip], [], day) == {
        "reason": "expenses",
        "title": "Italy",
        "destination": "Italy",
    }
    assert ed.travel_mode([], [{**trip, "end": "2026-03-09"}], [], day) is None
    assert ed.travel_mode([], [], [{"kind": "trip", "days": 0, "title": "Coast"}], day)["reason"] == "us"
    assert ed.travel_mode([], [], [{"kind": "trip", "days": 2, "title": "Coast"}], day) is None
    assert ed.travel_mode([ev("Dentist", "09:00", "10:00", "medical")], [], [], day) is None


async def test_travel_day_brief_shows_timetable_and_hides_the_rest(tmp_path):
    class Expenses:
        store = type(
            "S",
            (),
            {
                "groups": staticmethod(
                    lambda: [{"kind": "trip", "name": "Lisbon", "start": "2026-03-09", "end": "2026-03-12"}]
                )
            },
        )()

    facts = {
        "events": [ev("Train to Lisbon", "09:10", "13:40", "travel", "Central Station")],
        "leave": {"time": "08:30", "via": "train"},
        "commute": ["Next train 09:10 (+2)"],
        "kitchen": "milk expires today",
        "todos": {"today": ["Write report"]},
        "stocks": {"positions": [], "total": {"day_pct": 3.5}},
        "football": ["FC Test today"],
        "destination_weather": {"place": "Lisbon", "sky": "sunny", "min": 12, "max": 21, "rain_pct": 5},
    }
    p = BriefPrefs(
        __import__("personal_claude_assistant.board.store", fromlist=["KvStore"]).KvStore(tmp_path / "k.db")
    )
    travel = ed.travel_mode(facts["events"], [], [], TUE.date())
    brief = await build_brief(facts, TUE, p, BriefingConfig(style="brief2"), None, None, travel=travel)
    leads = brief.card.subtitle.splitlines()
    assert leads[0] == "Travel day: Train to Lisbon · leave by 08:30"
    assert any(x.startswith("Lisbon: sunny, 12–21°C") for x in leads)
    keys = {s.key for s in brief.card.sections}
    assert "travel" in keys and not keys & {"todos", "markets", "football"}
    travel_sec = next(s for s in brief.card.sections if s.key == "travel")
    assert travel_sec.lines[0] == "Leave by 08:30 (train)" and "Next train 09:10 (+2)" in travel_sec.lines
    assert not any("milk" in x for s in brief.card.sections for x in s.lines)


async def test_travel_day_service_uses_the_expense_group_and_destination_weather(tmp_path, monkeypatch):
    svc, chan, box = clocked(tmp_path, TUE, Cal())
    group = {"kind": "trip", "name": "Lisbon", "start": "2026-03-09", "end": "2026-03-12"}
    svc.base_ctx.extra["expenses"] = type(
        "E", (), {"store": type("S", (), {"groups": lambda s: [group]})()}
    )()
    seen = []

    async def fake_dw(ctx, place):
        seen.append(place)
        return {"place": "Lisbon", "sky": "sunny", "min": 12, "max": 21, "rain_pct": 5}

    monkeypatch.setattr(brief_service, "destination_weather", fake_dw)
    svc.base_ctx.todos.add("Write report", due="2026-03-10")
    await svc.run_now("briefing")
    card = chan.cards[-1]
    assert seen == ["Lisbon"] and card.subtitle.splitlines()[0].startswith("Travel day")
    assert not any(s.key == "todos" for s in card.sections)


# --- B50 evening shutdown ---


class TomorrowCal(Cal):
    async def day(self, d):
        s = datetime(d.year, d.month, d.day, 9, 0).astimezone()
        title = "Dentist" if d.day == 11 else "Standup"
        return [
            Event(
                "e2",
                "c1",
                "Main",
                title,
                s,
                s + timedelta(minutes=30),
                location="Main St 1" if d.day == 11 else "",
            )
        ]


async def test_evening_shutdown_card_alarm_and_pick(tmp_path):
    svc, chan, box = clocked(tmp_path, TUE.replace(hour=21), TomorrowCal())
    t = svc.base_ctx.todos
    done = t.add("Send invoice")
    t.update(done.id, status="done")
    t._db.execute("UPDATE todos SET done_at=? WHERE id=?", ("2026-03-10T12:00:00+00:00", done.id))
    t.add("Call the bank", due="2026-03-10")
    t.add("Read the paper")
    await svc.run_now("evening")
    card = chan.cards[-1]
    assert card.title.startswith("Evening")
    heads = {s.heading: s.lines for s in card.sections}
    assert heads["Carried over"] == ["↩ Call the bank"] and heads["Done today"] == ["✓ Send invoice"]
    assert any("Dentist" in x for x in heads["Tomorrow"])
    assert "One: Call the bank" in chan.actions and "Set alarm 07:45?" in chan.actions  # 09:00 - 75 min
    await chan.on_action("One: Call the bank")
    assert svc.prefs.tomorrow(date(2026, 3, 11)) == "Call the bank"
    await chan.on_action("Set alarm 07:45?")
    alarm = chan.cards[-1]
    assert alarm.kind == "action" and alarm.data["actions"][0]["type"] == "set_alarm"
    assert (alarm.data["actions"][0]["hour"], alarm.data["actions"][0]["minute"]) == (7, 45)
    # next morning that note is the one thing
    brief = await build_brief(
        {"events": [], "todos": {"today": ["Other"]}},
        datetime(2026, 3, 11, 8, 0),
        svc.prefs,
        svc.cfg.briefing,
        None,
        None,
    )
    assert "Call the bank" in brief.card.subtitle


async def test_evening_is_skipped_on_an_empty_day(tmp_path):
    svc, chan, box = clocked(tmp_path, TUE.replace(hour=21))
    await svc.run_now("evening")
    assert chan.cards == [] and chan.sent == []


def test_alarm_time_and_choices():
    assert ed.alarm_time(None, 60) == "07:00"
    assert ed.alarm_time("09:00", 75) == "07:45" and ed.alarm_time("06:00", 75) == "05:30"
    events = [ev("Dentist", "09:00", "10:00", "medical", "Main St"), ev("Standup", "10:00", "10:15", "work")]
    assert ed.one_thing_choices(["a", "a", "b"], events, 3) == ["a", "b", "Dentist 09:00"]


# --- shared fakes ---


def test_service_helpers_exist():
    assert Agent and Chan  # shared fakes from test_brief
