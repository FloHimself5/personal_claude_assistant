from datetime import datetime

from personal_claude_assistant.channels.app_ch import card_json
from personal_claude_assistant.core.card_list import summary_card
from personal_claude_assistant.core.interfaces import Card, CardRow
from personal_claude_assistant.todos.format import list_card
from personal_claude_assistant.todos.store import Todo

NOW = datetime(2026, 12, 15, 10, 0)


def _todo(i: int, **kw) -> Todo:
    base = {"horizon": "short", "due": None, "status": "open", "created_at": "", "done_at": None}
    return Todo(id=i, text=f"t{i}", **{**base, **kw})


def test_list_card_groups_and_collapses():
    todos = [_todo(1, due="2026-12-15"), _todo(2, due="2026-12-14"), _todo(3), _todo(4, priority="high")]
    card = list_card(todos, NOW)
    assert card and card.kind == "list" and card.collapsed_after == 5
    assert [r.group for r in card.rows][:2] == ["Overdue", "Today"]
    assert card.rows[0].action == "todo.done:2"
    assert any(r.text.endswith("!") for r in card.rows)


def test_list_card_empty_is_none():
    assert list_card([], NOW) is None


def test_card_json_keeps_new_fields():
    d = card_json(
        Card("x", kind="list", rows=[CardRow("a", group="g", action="todo.done:1")], collapsed_after=5)
    )
    assert d is not None
    assert (
        d["collapsed_after"] == 5 and d["rows"][0]["group"] == "g" and d["rows"][0]["action"] == "todo.done:1"
    )


def test_summary_card_rows_per_section():
    c = summary_card("Brief", "3 things", {"Mail": ["a", "b", "c"], "Day": ["d"]})
    assert c.subtitle == "3 things" and [r.text for r in c.rows] == ["a", "b", "d", "c"]
    assert c.collapsed_after == 5
