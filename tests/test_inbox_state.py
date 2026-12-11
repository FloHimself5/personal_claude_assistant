"""Inbox snooze/dismiss: persistence, reappearance on a changed fingerprint, every kind, the API, chat."""

import pytest
from fakes import Clock
from test_app_api import USER, make_client, pair, running  # noqa: F401

from personal_claude_assistant.app_api.devices import DeviceStore
from personal_claude_assistant.app_api.inbox_feature import InboxChat
from personal_claude_assistant.app_api.inbox_state import InboxState, parse_when
from personal_claude_assistant.channels.app_ch import AppChannel
from personal_claude_assistant.channels.app_log import AppLog
from personal_claude_assistant.core.notice import make_notice

NOW = 1_797_000_000.0


@pytest.fixture
def parts(tmp_path):
    clock = Clock()
    log = AppLog(tmp_path / "app.db", clock=clock)
    ch = AppChannel(log, USER, clock=clock)
    devices = DeviceStore(tmp_path / "app.db", clock=clock)
    yield ch, devices, clock
    log.close()
    devices.close()


def item(i="money:settle:EUR:bob", title="Settle up: pay Bob 10.00 EUR", **kw):
    return {"id": i, "kind": "money", "title": title, "body": "", "open": "money", **kw}


def test_snooze_hides_until_time_then_returns(parts):
    ch, _, _ = parts
    t = [NOW]
    st = InboxState(ch.log.connection(), lambda: t[0])
    st.snooze(item(), NOW + 3600)
    vis, snoozed = st.split([item()])
    assert vis == [] and [s["id"] for s in snoozed] == ["money:settle:EUR:bob"]
    assert snoozed[0]["until"] == NOW + 3600
    t[0] = NOW + 3601
    assert [i["id"] for i in st.split([item()])[0]] == ["money:settle:EUR:bob"]
    assert st.split([item()])[1] == []  # the expired row is gone


def test_dismiss_persists_and_returns_when_content_changes(parts):
    ch, _, _ = parts
    InboxState(ch.log.connection(), lambda: NOW).dismiss(item())
    st = InboxState(ch.log.connection(), lambda: NOW + 5)  # a new object = a restart: same db
    assert st.split([item()]) == ([], [])
    changed = item(title="Settle up: pay Bob 14.00 EUR")  # a new expense changed the amount
    assert st.split([changed])[0] == [changed]


def test_explicit_fingerprint_and_restore(parts):
    ch, _, _ = parts
    st = InboxState(ch.log.connection(), lambda: NOW)
    st.dismiss(item(fp="a"))
    assert st.split([item(title="reworded", fp="a")]) == ([], [])
    assert st.restore("money:settle:EUR:bob") and not st.restore("money:settle:EUR:bob")
    assert len(st.split([item(fp="a")])[0]) == 1


def test_parse_when():
    assert parse_when("tomorrow", NOW) > NOW
    assert parse_when("next_week", NOW) > parse_when("tomorrow", NOW)
    assert parse_when("later", NOW) > NOW and parse_when("2099-01-01", NOW) > NOW
    assert parse_when("2001-01-01", NOW) is None and parse_when("soon", NOW) is None
    assert parse_when(NOW + 60, NOW) == NOW + 60 and parse_when(NOW - 1, NOW) is None


async def test_api_every_kind_can_snooze_dismiss_and_undo(parts, tmp_path):
    ch, devices, clock = parts

    async def on(a: str) -> None: ...

    await ch.send_actions(USER, "Run X wants to send mail", ["Allow", "Deny"], on, once=True,
                          notice=make_notice("needs_you", open="task:1", inbox="approval"))  # fmt: skip
    await ch.send_actions(USER, "Calendar: add lunch?", ["Yes", "No"], on, once=True)
    src = lambda: [  # noqa: E731
        item(),
        {"id": "recipe_draft:1", "kind": "recipe", "title": "Recipe draft: Soup", "open": "recipes"},
        {"id": "paperwork:2", "kind": "paperwork", "title": "Pay Bank", "open": "paperwork"},
        {"id": "mail:reply:3", "kind": "mail", "title": "Needs reply: Anna", "open": "mail"},  # a future kind
    ]
    h = pair(devices)
    async with (
        make_client(ch, devices, clock, tmp_path, inbox_sources=[src]) as c,
        running(ch, lambda m: None),
    ):
        r = (await c.get("/api/v1/inbox", headers=h)).json()
        assert r["count"] == 6 and all(i["controls"] == ["snooze", "dismiss"] for i in r["items"])
        for n, i in enumerate(x["id"] for x in r["items"]):  # every kind: some snoozed, some dismissed
            path = "snooze" if n % 2 else "dismiss"
            body = {"id": i, "when": "tomorrow"} if path == "snooze" else {"id": i}
            assert (await c.post(f"/api/v1/inbox/{path}", headers=h, json=body)).status_code == 200
        r = (await c.get("/api/v1/inbox", headers=h)).json()
        assert r["count"] == 0 and r["snoozed_count"] == 3
        first = r["snoozed"][0]["id"]
        assert (await c.post("/api/v1/inbox/restore", headers=h, json={"id": first})).json() == {"ok": True}
        r = (await c.get("/api/v1/inbox", headers=h)).json()
        assert [i["id"] for i in r["items"]] == [first] and r["snoozed_count"] == 2
        bad = {"id": "nope", "when": "tomorrow"}
        assert (await c.post("/api/v1/inbox/snooze", headers=h, json=bad)).status_code == 404
        bad = {"id": first, "when": "whenever"}
        assert (await c.post("/api/v1/inbox/snooze", headers=h, json=bad)).status_code == 400
        assert (await c.post("/api/v1/inbox/dismiss", headers=h, json={"id": "nope"})).status_code == 404


def test_settle_item_has_fingerprint_and_open_action(tmp_path):
    from personal_claude_assistant.expenses import insights
    from personal_claude_assistant.expenses.service import ExpenseService
    from personal_claude_assistant.expenses.store import ExpenseStore

    svc = ExpenseService(ExpenseStore(tmp_path / "e.db"), "alex", {"alex": "Alex", "sam": "Sam"})
    svc.clock = lambda: NOW
    svc.add("Rent share", 500000, day="2026-11-01", payer="sam", category="home")
    settle = next(i for i in insights.inbox_items(svc) if i["id"].startswith("money:settle"))
    assert settle["open_action"] == "settle" and settle["fp"].count(":") == 2


def test_chat_command_snoozes_dismisses_lists_and_restores(parts):
    ch, _, _ = parts
    items = [item(), item("paperwork:1", "Pay Bank")]
    chat = InboxChat(ch, [], lambda: NOW)
    chat.sources = lambda: [lambda: items]  # type: ignore[method-assign]
    assert "1. [money]" in chat.command("") and "2. [money]" in chat.command("list")
    assert chat.command("snooze 1 tomorrow").startswith("Snoozed until")
    assert chat.command("dismiss 1").startswith("Dismissed: Pay Bank")  # n counts the visible list
    assert chat.command("").startswith("Snoozed:")
    assert chat.command("restore 1").startswith("Back in the inbox")
    assert chat.command("snooze 1 whenever").startswith("When?")
    assert chat.command("bogus").startswith("Usage")
    assert chat.run("dismiss", "99") == "No such inbox item."
