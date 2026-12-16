"""Briefing: slipped to-dos with reschedule buttons, the 'To confirm' inbox section (todos wave 2)."""

from pathlib import Path

from test_routines import Clock, dt, make_ctx, make_service

from personal_claude_assistant.routines import collectors
from personal_claude_assistant.routines.brief import confirm_lines, todo_actions
from personal_claude_assistant.routines.brief_sections import _todos
from personal_claude_assistant.routines.compose import _todo_lines


async def test_collector_splits_slipped_and_lists_inbox(tmp_path: Path):
    ctx = make_ctx(tmp_path)
    ctx.todos.add("late", due="2026-03-09")
    ctx.todos.add("long gone", due="2026-03-01")
    ctx.todos.add("Pay invoice", due="2026-03-20", source="mail_auto")
    t = await collectors.todos(ctx, "briefing")
    assert t["overdue"] == ["late"] and [x["text"] for x in t["slipped"]] == ["long gone"]
    assert t["slipped"][0]["days"] == 9
    assert [x["text"] for x in t["inbox"]] == ["Pay invoice"]
    assert all("Pay invoice" not in x for x in t["today"])  # the inbox is not on the list


def test_lines_and_buttons():
    t = {
        "slipped": [{"id": 4, "text": "old a", "days": 4}, {"id": 5, "text": "old b", "days": 9}],
        "inbox": [{"id": 7, "text": "Pay invoice", "due": "2026-12-24"}],
    }
    assert any("2 slipped" in x for x in _todo_lines(t))
    assert "2 slipped: move them to tomorrow?" in _todos(t, 3)[0]
    assert confirm_lines(t["inbox"]) == ["Pay invoice (due 2026-12-24)"]
    acts = todo_actions(t)
    assert [a.kind for a in acts] == ["todo_move"] * 3 + ["todo_drop", "todo_accept", "todo_drop"]
    assert acts[0].data == {"id": 5, "when": "tomorrow"}  # the oldest slipped item first
    assert len({a.label for a in acts}) == len(acts)  # labels key the callbacks
    assert todo_actions({}) == []


async def test_button_actions_change_the_store(tmp_path: Path):
    clock = Clock(dt("2026-03-10 08:00"))
    svc, chan, _ = make_service(tmp_path, clock)
    todos = svc.base_ctx.todos
    old = todos.add("long gone", due="2026-03-01")
    mail = todos.add("Pay invoice", source="mail_auto")
    gift = todos.add("Gift", source="birthday")
    await svc._todo_action("todo_move", {"id": old.id, "when": "tomorrow"})
    assert (todos.get(old.id).due or "")[:10] > "2026-03-01"
    await svc._todo_action("todo_accept", {"id": mail.id})
    assert todos.get(mail.id).accepted_at
    await svc._todo_action("todo_drop", {"id": gift.id})
    assert todos.get(gift.id).archived_at
    await svc._todo_action("todo_drop", {"id": 999})
    assert len(chan.sent) == 4 and "gone" in chan.sent[-1][1]


async def test_weekly_todos_review_is_opt_in_and_templated(tmp_path: Path):
    from datetime import datetime

    from personal_claude_assistant.config import RoutinesConfig
    from personal_claude_assistant.routines.todos_review import compose_review

    clock = Clock(dt("2026-03-15 19:00"))
    svc, _chan, _ = make_service(tmp_path, clock)
    assert "todos_review" not in {b.key for b in svc.builtins()}  # off by default
    todos = svc.base_ctx.todos
    assert compose_review(todos, datetime(2026, 3, 15), "en") is None
    todos.add("long gone", due="2026-03-01")
    todos.add("Pay invoice", source="mail_auto")
    todos.add("Water the plants")
    de, acts = compose_review(todos, datetime(2026, 3, 15), "de")
    assert "Wochenrueckblick" in de and "Liegengeblieben" in de and "Zu bestaetigen" in de
    en, _ = compose_review(todos, datetime(2026, 3, 15), "en")
    assert "Weekly to-do review" in en and "Oldest open" in en
    assert len({a.label for a in acts}) == len(acts)
    cfg = RoutinesConfig(news={"enabled": False}, todos_review={"enabled": True, "language": "en"})
    (tmp_path / "b").mkdir()
    svc2, chan2, _ = make_service(tmp_path / "b", clock, cfg=cfg)
    assert "todos_review" in {b.key for b in svc2.builtins()}
    svc2.base_ctx.todos.add("long gone", due="2026-03-01")
    assert await svc2.run_now("todos_review") == "Done."
    assert "Weekly to-do review" in chan2.sent[0][1]
