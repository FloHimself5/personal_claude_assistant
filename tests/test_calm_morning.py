# ruff: noqa: E501
"""A27 calm morning: a clearly short night (health sync) delays and shortens the brief and holds non-urgent
notices until mid-morning; one done-log line; level off / no data / enough sleep change nothing."""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from fakes import Clock, FakeNotify
from test_brief import TUE, service

from personal_claude_assistant.config import RoutinesConfig
from personal_claude_assistant.core import autonomy as au
from personal_claude_assistant.core.autonomy import Policy
from personal_claude_assistant.core.autonomy_service import Autonomy, set_autonomy
from personal_claude_assistant.core.donelog import DoneLog
from personal_claude_assistant.core.notice import make_notice
from personal_claude_assistant.core.noticegate import NoticeGate
from personal_claude_assistant.routines import brief as brief_mod
from personal_claude_assistant.routines import calm_morning as C

DAY = TUE.date()


def health(minutes):
    """HealthService stand-in: the cached day rows (health.store.get_range)."""
    rows = {} if minutes is None else {DAY.isoformat(): (SimpleNamespace(sleep_min=minutes), 0.0)}
    return SimpleNamespace(archive=None, store=SimpleNamespace(get_range=lambda a, b: rows))


def make(tmp_path, sleep_min, level=None):
    cfg = RoutinesConfig(briefing={"style": "brief2"}, news={"enabled": False})
    svc, chan = service(tmp_path, "brief2", None, cfg)
    box = [TUE.replace(hour=6, minute=40)]
    svc._now = lambda: box[0]
    svc.base_ctx.health = health(sleep_min)
    gclock = Clock(datetime(2026, 3, 10, 6, 40, tzinfo=UTC))
    gate = NoticeGate(tmp_path / "n.db", "", [], UTC, "en", lambda: gclock.t)
    svc.base_ctx.extra["notifications"] = gate
    auto = Autonomy(Policy(levels={C.KIND: level} if level else {}), DoneLog(), FakeNotify())
    set_autonomy(auto)
    return svc, chan, box, gate, auto


@pytest.fixture(autouse=True)
def _clean():
    yield
    set_autonomy(None)
    au.unregister_kind(C.KIND)


def test_is_short():
    assert C.is_short(270, 5.5) and not C.is_short(330, 5.5) and not C.is_short(None, 5.5)
    assert not C.is_short(20, 5.5)  # a partial sync, not a night
    assert (
        C.last_night_sleep_min(health(400), DAY) == 400 and C.last_night_sleep_min(health(None), DAY) is None
    )
    assert C.last_night_sleep_min(None, DAY) is None


async def test_short_night_delays_the_brief_and_holds_notices(tmp_path):
    svc, chan, box, gate, auto = make(tmp_path, 270)
    out = svc.wake("alarm_dismissed")
    assert out == {"ok": True, "delivered": False, "why": "calm_morning"}
    await svc.drain()
    assert chan.sent == []  # not yet
    row = auto.log.recent(1)[0]
    assert row["kind"] == C.KIND and row["level"] == "silent" and "4h30" in row["title"]
    assert auto.notify.sent == []  # silent
    assert gate.calm_now() and gate.consider("Parcel", make_notice("report"))
    assert not gate.consider("Fire", make_notice("safety"))  # urgent still passes
    assert svc.wake("first_unlock")["why"] == "calm_morning"  # a second wake event changes nothing
    box[0] = TUE.replace(hour=7, minute=20)
    svc.tick(box[0])
    await svc.drain()
    assert chan.sent == []  # delay (45 min after 06:40) not over
    box[0] = TUE.replace(hour=7, minute=26)
    svc.tick(box[0])
    await svc.drain()
    assert len(chan.cards) == 1 and chan.cards[0].title.startswith("Good morning")
    assert svc.day_state.get(DAY).delivered == "calm"
    assert gate.morning_info() == ["Parcel"]  # the held line shows up in the brief's night block


async def test_the_gate_lets_go_at_the_hold_time(tmp_path):
    svc, chan, box, gate, auto = make(tmp_path, 270)
    svc.wake("alarm_dismissed")
    await svc.drain()
    assert gate.calm_until is not None and gate.calm_until.hour == 10
    assert gate.calm_now(datetime(2026, 3, 10, 9, 59, tzinfo=UTC))
    assert not gate.calm_now(datetime(2026, 3, 10, 10, 0, tzinfo=UTC))
    sent = []

    async def send(text, **kw):
        sent.append(text)

    assert gate.consider("Parcel", make_notice("report"))
    assert await gate.release(send, datetime(2026, 3, 10, 9, 30, tzinfo=UTC)) is False  # still calm
    assert await gate.release(send, datetime(2026, 3, 10, 10, 5, tzinfo=UTC)) is True
    assert len(sent) == 1 and "Parcel" in sent[0]


async def test_undo_lifts_the_hold(tmp_path):
    svc, chan, box, gate, auto = make(tmp_path, 270)
    svc.wake("alarm_dismissed")
    await svc.drain()
    assert gate.calm_now()
    assert await auto.undo(auto.log.recent(1)[0]["id"]) == "undone"
    assert not gate.calm_now()


async def test_a_normal_night_changes_nothing(tmp_path):
    svc, chan, box, gate, auto = make(tmp_path, 420)
    assert svc.wake("alarm_dismissed")["delivered"] is True
    await svc.drain()
    assert len(chan.cards) == 1 and not gate.calm_now() and auto.log.recent(5) == []


async def test_no_sleep_data_changes_nothing(tmp_path):
    svc, chan, box, gate, auto = make(tmp_path, None)
    assert svc.wake("alarm_dismissed")["delivered"] is True
    assert auto.log.recent(5) == []


async def test_level_off_keeps_the_normal_morning(tmp_path):
    svc, chan, box, gate, auto = make(tmp_path, 270, level="off")
    assert svc.wake("alarm_dismissed")["delivered"] is True
    await svc.drain()
    assert not gate.calm_now() and auto.log.recent(5) == []


async def test_a_short_night_makes_the_brief_shorter(tmp_path, monkeypatch):
    budgets = []
    real = brief_mod.rules.apply_budget

    def spy(secs, budget, *a, **kw):
        budgets.append(budget)
        return real(secs, budget, *a, **kw)

    monkeypatch.setattr(brief_mod.rules, "apply_budget", spy)
    svc, chan, box, gate, auto = make(tmp_path, 420)
    await svc._brief2(manual=True)
    svc2, chan2, box2, gate2, auto2 = make(tmp_path / "b", 270)
    await svc2._brief2(manual=True)
    await svc2.drain()
    assert budgets[1] < budgets[0] and budgets[1] >= 4
