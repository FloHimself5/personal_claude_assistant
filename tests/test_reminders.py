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
