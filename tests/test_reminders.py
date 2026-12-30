from datetime import datetime

import pytest

from personal_claude_assistant.config import RemindersConfig
from personal_claude_assistant.reminders.service import ReminderService, ReminderStore
from personal_claude_assistant.todos.store import TodoStore

CFG = RemindersConfig()


class Sink:
    def __init__(self) -> None:
        self.texts: list[str] = []
        self.fail = False

    async def __call__(self, text: str) -> None:
        if self.fail:
            raise RuntimeError("down")
        self.texts.append(text)


@pytest.fixture
def env(tmp_path):
    db = tmp_path / "state.db"
    todos = TodoStore(db)
    sink = Sink()
    svc = ReminderService(todos, ReminderStore(db), sink, CFG)
    return todos, svc, sink


def dt(s: str) -> datetime:
    return datetime.strptime(s, "%Y-%m-%d %H:%M")


@pytest.mark.parametrize(
    ("title", "due", "before", "at", "text", "later"),
    [
        ("call", "2026-03-10 15:00", "13:59", "14:00", "⏰ In 60 min: call (#1, due 15:00)", "14:30"),
        (
            "tax",
            "2026-03-10",
            "07:59",
            "08:00",
            "**Today**\n• tax (#1)\nReply /done <id> when finished.",
            "09:00",
        ),
    ],
    ids=["lead-window", "date-only-morning"],
)
async def test_reminder_fires_exactly_at_its_boundary_once(env, title, due, before, at, text, later):
    todos, svc, sink = env
    todos.add(title, due=due)
    await svc.tick(dt(f"2026-03-10 {before}"))
    assert sink.texts == []
    await svc.tick(dt(f"2026-03-10 {at}"))
    assert sink.texts == [text]
    await svc.tick(dt(f"2026-03-10 {later}"))  # dedup
    assert len(sink.texts) == 1


async def test_no_lead_after_due(env):
    todos, svc, sink = env
    todos.add("call", due="2026-03-10 15:00")
    await svc.tick(dt("2026-03-10 15:00"))
    assert not any("In " in t for t in sink.texts)


async def test_late_start_sends_at_first_tick(env):
    todos, svc, sink = env
    todos.add("tax", due="2026-03-10")
    await svc.tick(dt("2026-03-10 13:00"))
    assert len(sink.texts) == 1


async def test_overdue_once_per_day_and_again_next_day(env):
    todos, svc, sink = env
    todos.add("old", due="2026-03-09")
    await svc.tick(dt("2026-03-10 07:00"))
    assert sink.texts == []
    await svc.tick(dt("2026-03-10 08:00"))
    await svc.tick(dt("2026-03-10 12:00"))
    assert len(sink.texts) == 1 and "**Overdue**" in sink.texts[0]
    await svc.tick(dt("2026-03-11 08:00"))
    assert len(sink.texts) == 2


async def test_timed_overdue(env):
    todos, svc, sink = env
    todos.add("late", due="2026-03-10 06:00")
    await svc.tick(dt("2026-03-10 08:00"))
    assert "**Overdue**" in sink.texts[0]


async def test_morning_bundled_into_one_message(env):
    todos, svc, sink = env
    todos.add("a", due="2026-03-10")
    todos.add("b", due="2026-03-08")
    todos.add("c", due="2026-03-09")
    await svc.tick(dt("2026-03-10 08:00"))
    assert sink.texts == [
        "**Today**\n• a (#1)\n**Overdue**\n• b (#2, due 2026-03-08)\n• c (#3, due 2026-03-09)"
        "\nReply /done <id> when finished."
    ]


async def test_short_notice_todo_left_open_is_not_announced_again_after_a_month(env):
    todos, svc, sink = env
    t = todos.add("tea")
    todos._db.execute(
        "UPDATE todos SET due=?, created_at=? WHERE id=?", ("2026-03-10 15:20", "2026-03-10T15:00:00", t.id)
    )
    todos._db.commit()
    for day in ("2026-03-10 15:20", "2026-04-09 15:19", "2026-04-09 15:21", "2026-04-20 09:00"):
        await svc.tick(dt(day))
    assert len(sink.texts) == 1


async def test_changed_deadline_rearms(env):
    todos, svc, sink = env
    t = todos.add("call", due="2026-03-10 15:00")
    await svc.tick(dt("2026-03-10 14:30"))
    todos.update(t.id, due="2026-03-10 17:00")
    await svc.tick(dt("2026-03-10 16:30"))
    assert len(sink.texts) == 2 and "17:00" in sink.texts[1]


async def test_done_ignored(env):
    todos, svc, sink = env
    t = todos.add("x", due="2026-03-09")
    todos.update(t.id, status="done")
    await svc.tick(dt("2026-03-10 09:00"))
    assert sink.texts == []


async def test_send_failure_not_recorded(env):
    todos, svc, sink = env
    todos.add("x", due="2026-03-10")
    sink.fail = True
    await svc.tick(dt("2026-03-10 09:00"))
    assert sink.texts == []
    sink.fail = False
    await svc.tick(dt("2026-03-10 09:01"))
    assert len(sink.texts) == 1


def test_morning_time_validated():
    with pytest.raises(ValueError):
        RemindersConfig(morning_time="25:00")


async def test_timed_reminders_ring_in_quiet_hours_and_the_rest_is_held(tmp_path, monkeypatch):
    """Through the real wiring: alert sender, notice tag, gate."""
    from types import SimpleNamespace

    from fakes import DtClock, FakeChannel

    from personal_claude_assistant.config import Settings
    from personal_claude_assistant.core.interfaces import AppContext
    from personal_claude_assistant.core.notice import tagged
    from personal_claude_assistant.core.noticegate import NoticeGate
    from personal_claude_assistant.core.notify import Notify
    from personal_claude_assistant.wiring import run
    from personal_claude_assistant.wiring.ops import _alert_sender

    ch = FakeChannel()
    notify = Notify({"discord": ch}, "discord", lambda: {"discord": "1"})
    clock = DtClock(dt("2026-03-10 23:00").astimezone())
    notify.gate = NoticeGate(tmp_path / "n.db", "22:00-09:00", [], None, "en", clock)
    settings = Settings(base_dir=tmp_path, data_dir=tmp_path)
    alert = _alert_sender(settings, AppContext(settings=settings, channels=notify.channels), notify)
    todos = TodoStore(tmp_path / "state.db")
    made = []

    class Wired(Exception):
        """Only the reminders part of the wiring is needed."""

    def bg(app, coro, name):
        made.append(coro.cr_frame.f_locals["self"])
        coro.close()
        raise Wired

    monkeypatch.setattr(run, "_bg", bg)
    with pytest.raises(Wired):
        run._start_alerts(
            SimpleNamespace(settings=settings, stop=None, alert=alert, todo_store=todos, notifier=None)
        )
    svc = made[0]

    tea = todos.add("tea", "short", None)
    todos.update(tea.id, remind_at="2026-03-10 23:00")
    todos.add("train", "short", "2026-03-10 23:30")
    todos.add("invoice", "short", "2026-03-10 23:40", source="routine")  # an automation set this time
    await svc.tick(dt("2026-03-10 23:00"))
    assert sorted(m.text for m in ch.sent) == ["⏰ In 30 min: train (#2, due 23:30)", "⏰ tea (#1)"]
    assert {(m.notice.kind, m.notice.tier) for m in ch.sent} == {("time_critical", "act_now")}  # with sound
    assert [line for _, line, _ in notify.gate.pending()] == ["⏰ In 40 min: invoice (#3, due 23:40)"]

    todos.add("tax", "short", "2026-03-11")
    await svc.tick(dt("2026-03-11 08:30"))  # the morning list is no reminder for a certain time
    assert len(ch.sent) == 2 and len(notify.gate.pending()) == 2

    await tagged(alert, "nudge", open="today")("Pill")  # how routines_care posts: still held
    assert len(ch.sent) == 2 and notify.gate.pending()[-1][1] == "Pill"
