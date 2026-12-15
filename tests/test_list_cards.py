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


def test_brief_summary_card_long_becomes_list():
    from personal_claude_assistant.core.card_list import brief_summary_card
    from personal_claude_assistant.core.interfaces import CardButton, CardSection

    secs = [
        CardSection("Today", [f"a{i}" for i in range(5)]),
        CardSection("Mail", [f"m{i}" for i in range(4)]),
    ]
    card = Card(
        "Brief", subtitle="Busy day\nTwo mails", sections=secs, buttons=[CardButton("Plan")], footer="f"
    )
    out = brief_summary_card(card)
    assert out.kind == "list" and out.subtitle == "Busy day · Two mails"
    assert [r.text for r in out.rows][:4] == ["a0", "a1", "m0", "m1"] and len(out.rows) == 9
    assert out.collapsed_after == 5 and out.buttons == card.buttons and out.footer == "f"


def test_brief_summary_card_short_unchanged():
    from personal_claude_assistant.core.card_list import brief_summary_card
    from personal_claude_assistant.core.interfaces import CardSection

    card = Card("Brief", sections=[CardSection("Today", ["a", "b"])])
    assert brief_summary_card(card) is card


def test_shopping_card_rows_have_done_action():
    from personal_claude_assistant.core.card_list import shopping_card

    card = shopping_card([(3, "Milk", ""), (4, "Eggs", "x")])
    assert card and [r.action for r in card.rows] == ["shop.done:3", "shop.done:4"]
    assert shopping_card([]) is None


def test_mail_and_search_cards_have_no_actions():
    from personal_claude_assistant.core.card_list import mail_card, search_card

    m = mail_card([{"name": "Ann", "subject": "Hi", "category": "personal", "summary": "s"}])
    assert m and m.rows[0].text == "Ann: Hi" and m.rows[0].meta == "personal · s" and not m.rows[0].action
    s = search_card([{"title": " A  b ", "snippet": "x" * 300, "url": "u"}])
    assert s and s.rows[0].text == "A b" and len(s.rows[0].meta) == 120 and not s.rows[0].action
    assert mail_card([]) is None and search_card([]) is None


def test_reminder_morning_card_groups_with_done():
    from personal_claude_assistant.reminders.service import Reminder, morning_card

    rs = [Reminder(2, "overdue", "x", ("a", "b")), Reminder(1, "due_today", "y", ("c", "d"))]
    card = morning_card(rs, [_todo(1), _todo(2)])
    assert card and [(r.group, r.action) for r in card.rows] == [
        ("Today", "todo.done:1"),
        ("Overdue", "todo.done:2"),
    ]
    assert card.rows[0].text == "#1 t1" and morning_card([], []) is None


def test_shop_command_sends_card_on_app_only(tmp_path):
    import asyncio
    from types import SimpleNamespace

    from fakes import CardChannel

    from personal_claude_assistant.kitchen.commands import shop_command_app
    from personal_claude_assistant.kitchen.service import KitchenService
    from personal_claude_assistant.kitchen.store import KitchenStore

    store = KitchenStore(tmp_path / "k.db")
    svc = KitchenService(store)
    store.shopping_add("Milk")
    app, other = CardChannel(), CardChannel()
    app.name = "app"
    handle = shop_command_app(svc, {"app": app, "other": other})
    assert asyncio.run(handle(SimpleNamespace(channel="app", chat_id="c", message_id="1"), "")) == ""
    card = app.sent[0][1]
    assert card and card.kind == "list" and card.rows[0].action.startswith("shop.done:")
    assert "Milk" in asyncio.run(handle(SimpleNamespace(channel="other", chat_id="c", message_id="1"), ""))
