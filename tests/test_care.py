"""Care reminders: slot planning, one follow-up then stop, taken button, log, /meds and the API-less tools."""

from datetime import datetime, timedelta

import pytest
from fakes import DtClock as Clock

from personal_claude_assistant.config import CareConfig
from personal_claude_assistant.routines_care.logic import DAYS, Med, Slot, plan
from personal_claude_assistant.routines_care.service import TAKEN, CareService
from personal_claude_assistant.routines_care.store import CareStore

D = datetime(2026, 12, 11, 7, 59)  # a Friday
VIT = Med(1, "vitamin D", "08:00", DAYS)


def test_plan_announces_once_from_the_time_on():
    assert plan([VIT], [], D, 30, 6) == []  # not yet
    at = D.replace(minute=0, hour=8)
    assert [s.kind for s in plan([VIT], [], at, 30, 6)] == ["remind"]
    done = Slot(1, 1, "2026-12-11", at.timestamp(), "pending")
    assert plan([VIT], [done], at + timedelta(minutes=5), 30, 6) == []  # already announced today
    assert plan([VIT], [], at + timedelta(hours=7), 30, 6) == []  # too late (assistant was off)


def test_plan_days_and_disabled():
    weekdays = Med(1, "x", "08:00", ("mon", "tue", "wed", "thu", "fri"))
    sat = datetime(2026, 12, 12, 8, 1)
    assert plan([weekdays], [], sat, 30, 6) == []
    assert plan([Med(2, "y", "08:00", DAYS, enabled=False)], [], sat, 30, 6) == []


def test_plan_one_followup_then_stop():
    at = datetime(2026, 12, 11, 8, 0)
    s = Slot(1, 1, "2026-12-11", at.timestamp(), "pending")
    assert plan([VIT], [s], at + timedelta(minutes=29), 30, 6) == []
    steps = plan([VIT], [s], at + timedelta(minutes=30), 30, 6)
    assert [(x.kind, x.slot.id) for x in steps] == [("followup", 1)]
    after = Slot(1, 1, "2026-12-11", at.timestamp(), "missed", (at + timedelta(minutes=30)).timestamp())
    assert plan([VIT], [after], at + timedelta(hours=2), 30, 6) == []
    taken = Slot(1, 1, "2026-12-11", at.timestamp(), "taken")
    assert plan([VIT], [taken], at + timedelta(hours=2), 30, 6) == []


@pytest.fixture
def parts(tmp_path):
    sent = []
    clock = Clock(datetime(2026, 12, 11, 7, 0))

    async def send(text, actions=None):
        sent.append((text, actions))

    svc = CareService(CareConfig(), CareStore(tmp_path / "care.db"), send, clock)
    yield svc, sent, clock
    svc.store.close()


async def test_full_day_taken_button(parts):
    svc, sent, clock = parts
    svc.add("vitamin D", "08:00")
    await svc.tick()
    assert sent == []
    clock.now = datetime(2026, 12, 11, 8, 0)
    await svc.tick()
    await svc.tick()  # not announced twice
    assert len(sent) == 1 and "vitamin D" in sent[0][0] and TAKEN in sent[0][1]
    await sent[0][1][TAKEN]()
    clock.now = datetime(2026, 12, 11, 8, 40)
    await svc.tick()
    assert len(sent) == 1  # taken: no follow-up
    assert "1 taken, 0 missed" in svc.log_text()


async def test_unanswered_gets_one_followup_and_is_logged_missed(parts):
    svc, sent, clock = parts
    svc.add("vitamin D", "08:00")
    clock.now = datetime(2026, 12, 11, 8, 0)
    await svc.tick()
    clock.now = datetime(2026, 12, 11, 8, 31)
    await svc.tick()
    assert len(sent) == 2 and "Still open" in sent[1][0]
    clock.now = datetime(2026, 12, 11, 12, 0)
    await svc.tick()
    assert len(sent) == 2  # then it stops
    assert "0 taken, 1 missed" in svc.log_text()
    assert svc.take("vitamin") == "✓ vitamin D taken."  # a late answer still counts
    assert "1 taken, 0 missed" in svc.log_text()


async def test_meds_command(parts):
    svc, _, _ = parts
    assert "No routines" in await svc.command(None, "")
    assert "Added #1" in await svc.command(None, "add 8:00 vitamin D weekdays")
    assert "mon,tue,wed,thu,fri" in await svc.command(None, "")
    assert "Error" in await svc.command(None, "add 99:00 x")
    assert svc.store.meds()[0].text == "vitamin D"
    assert await svc.command(None, "taken") == "Nothing open."
    assert await svc.command(None, "rm 1") == "Removed."
    assert "Usage" in await svc.command(None, "huh") or "/meds" in await svc.command(None, "huh")


async def test_a_reminder_that_could_not_be_sent_is_tried_again(parts):
    svc, sent, clock = parts
    svc.add("Vitamin D", "08:00")
    ok, down = svc.send, True

    async def send(text, actions=None):
        if down:
            raise RuntimeError("no channel")
        await ok(text, actions)

    svc.send = send
    clock.now = datetime(2026, 12, 11, 8, 0)
    await svc.tick()
    assert sent == []
    down = False
    clock.now = datetime(2026, 12, 11, 8, 1)
    await svc.tick()
    await svc.tick()
    assert len(sent) == 1
    down = True
    clock.now = datetime(2026, 12, 11, 8, 40)
    await svc.tick()
    down = False
    await svc.tick()
    await svc.tick()
    assert len(sent) == 2
