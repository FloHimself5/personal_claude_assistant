"""Inbox rules: only real asks from the chat, information expires, "Clear info" never touches asks."""

import pytest
from test_app_api import USER, Clock, make_client, pair  # noqa: F401

from personal_claude_assistant.app_api.devices import DeviceStore
from personal_claude_assistant.app_api.inbox import build_inbox
from personal_claude_assistant.app_api.inbox_rules import InboxRules, button_class, clearable, is_ask
from personal_claude_assistant.channels.app_ch import AppChannel
from personal_claude_assistant.channels.app_log import AppLog
from personal_claude_assistant.config import AppConfig
from personal_claude_assistant.core.interfaces import Notice, OutgoingMessage
from personal_claude_assistant.core.notice import make_notice

LONG = 10**8  # button callbacks that outlive the clock jumps below
HOUR = 3600


@pytest.fixture
def parts(tmp_path):
    clock = Clock()
    log = AppLog(tmp_path / "app.db", clock=clock)
    ch = AppChannel(log, USER, clock=clock)
    devices = DeviceStore(tmp_path / "app.db", clock=clock)
    yield ch, devices, clock
    log.close()
    devices.close()


async def nop(a: str) -> None: ...


def acts(*labels: str, aid: str = "") -> list[dict[str, str]]:
    return [{"label": x, "action_id": aid or x} for x in labels]


@pytest.mark.parametrize(
    ("label", "aid", "want"),
    [
        ("Details", "", "info"),
        ("Show details", "details", "info"),
        ("↩️ Undo", "", "info"),
        ("Rückgängig", "undo", "info"),
        ("Open #12", "", "info"),
        ("Retry", "", "info"),
        ("Kitchen on", "say:/light on Kitchen", "info"),
        ("Approve", "", "decision"),
        ("Allow for this task", "", "decision"),
        ("Übernehmen", "apply", "decision"),
        ("Skip", "", "decision"),
        ("Reply", "", "decision"),
        ("Archive · 2", "", "decision"),  # unknown label: counts as a decision (never hide a real ask)
        ("Remind me at 18:00", "say:Remind me at 18:00 today: x", "decision"),
    ],
)
def test_button_class_table(label, aid, want):
    assert button_class(label, aid or label) == want


def test_is_ask_overrides_tags_kinds_and_buttons():
    assert not is_ask({}, acts("Details", "Undo"))
    assert is_ask({}, acts("Details", "Approve"))
    assert is_ask({"inbox": "approval"}, acts("Details"))
    assert is_ask({"kind": "needs_you"}, [])
    assert is_ask({"kind": "conversation"}, acts("OK"))
    assert not is_ask({"inbox": "digest"}, acts("Details"))
    assert not is_ask({"inbox_ask": False, "inbox": "approval"}, acts("Approve"))  # producer override wins
    assert is_ask({"inbox_ask": True}, acts("Details"))


def test_clearable_never_asks():
    assert clearable({"urgency": "low", "ask": False})
    assert not clearable({"urgency": "low", "ask": True})
    assert not clearable({"urgency": "high", "ask": False})
    assert not clearable({"urgency": "normal"})  # unknown: kept


def test_config_defaults_and_rules():
    cfg = AppConfig().inbox
    assert (cfg.only_asks, cfg.info_ttl_hours, cfg.card_max_age_days) == (True, 24, 3)
    r = InboxRules.from_config(cfg)
    assert r == InboxRules() and InboxRules.from_config(None) == InboxRules()


async def test_only_asks_enter_the_inbox(parts):
    ch, _, clock = parts
    await ch.send_actions(USER, "Email: Done", ["Details", "Undo"], nop, timeout=LONG)
    await ch.send_actions(USER, "Lights on", ["Undo"], nop, timeout=LONG)
    await ch.send_actions(USER, "Draft ready", ["Approve", "Discard"], nop, timeout=LONG)
    await ch.send_actions(
        USER, "Jobhunt: Done", ["Apply · 1"], nop, timeout=LONG,
        notice=make_notice("report", "for_you", inbox_ask=False),
    )  # fmt: skip
    await ch.send_actions(
        USER, "Workout: progress?", ["Details"], nop, timeout=LONG, notice=Notice(inbox_ask=True)
    )
    v = build_inbox(ch, [])
    assert sorted(i["title"] for i in v["items"]) == ["Draft ready", "Workout: progress?"]
    assert v["count"] == 2 and v["info_count"] == 0 and all(i["ask"] for i in v["items"])
    loose = build_inbox(ch, [], rules=InboxRules(only_asks=False))
    assert loose["count"] == 5 and loose["info_count"] == 3  # config loosens it; info is clearable


async def test_info_ttl_and_card_age_expire(parts):
    ch, _, clock = parts
    await ch.send(
        OutgoingMessage(USER, "Digest\n• one", notice=make_notice("report", "for_you", inbox="digest"))
    )
    await ch.send_actions(USER, "Approve the plan?", ["Approve", "Deny"], nop, timeout=LONG)
    assert build_inbox(ch, [])["count"] == 2
    clock.advance(25 * HOUR)  # the digest is past the info TTL; the ask stays
    assert [i["title"] for i in build_inbox(ch, [])["items"]] == ["Approve the plan?"]
    assert build_inbox(ch, [], rules=InboxRules(info_ttl_hours=0))["count"] == 2  # 0 = never expires
    clock.advance(3 * 24 * HOUR)  # card older than card_max_age_days: no longer counts...
    assert build_inbox(ch, [])["count"] == 0
    assert ch.actionable(ch.log.history(USER, None, 10)[-1]["id"])  # ...but its buttons still work
    assert build_inbox(ch, [], rules=InboxRules(card_max_age_days=0, info_ttl_hours=0))["count"] == 2


async def test_feature_sources_are_asks_and_keep_their_items(parts):
    ch, _, clock = parts
    src = lambda: [  # noqa: E731
        {"id": "autonomy:1", "kind": "approval", "title": "Send reply?", "created": 1.0},
        {"id": "x:info", "kind": "other", "title": "FYI", "ask": False, "urgency": "low"},
    ]
    clock.advance(30 * 24 * HOUR)
    v = build_inbox(ch, [src])
    assert {i["id"]: i["ask"] for i in v["items"]} == {"autonomy:1": True, "x:info": False}
    assert v["info_count"] == 1


async def test_clear_info_api_never_touches_asks_and_restores(parts, tmp_path):
    ch, devices, clock = parts
    await ch.send(
        OutgoingMessage(USER, "Digest\n• one", notice=make_notice("report", "for_you", inbox="digest"))
    )
    await ch.send(
        OutgoingMessage(USER, "Digest\n• two", notice=make_notice("report", "for_you", inbox="digest"))
    )
    await ch.send_actions(
        USER, "Run X wants to send mail", ["Allow", "Deny"], nop, timeout=LONG,
        notice=make_notice("needs_you", inbox="approval"),
    )  # fmt: skip
    src = lambda: [{"id": "autonomy:7", "kind": "approval", "title": "Reply draft", "urgency": "normal"}]  # noqa: E731
    h = pair(devices)
    async with make_client(ch, devices, clock, tmp_path, inbox_sources=[src]) as c:
        r = (await c.get("/api/v1/inbox", headers=h)).json()
        assert r["count"] == 4 and r["info_count"] == 2
        res = (await c.post("/api/v1/inbox/clear", headers=h, json={"scope": "info"})).json()
        assert res["count"] == 2 and all(i.startswith("msg:") for i in res["ids"])
        r = (await c.get("/api/v1/inbox", headers=h)).json()
        assert {i["kind"] for i in r["items"]} == {"approval"} and r["count"] == 2 and r["info_count"] == 0
        assert (await c.post("/api/v1/inbox/clear", headers=h, json={"scope": "all"})).status_code == 400
        back = (await c.post("/api/v1/inbox/restore", headers=h, json={"ids": res["ids"]})).json()
        assert back["count"] == 2
        assert (await c.get("/api/v1/inbox", headers=h)).json()["count"] == 4
        # dismiss accepts a list too
        d = (await c.post("/api/v1/inbox/dismiss", headers=h, json={"ids": [*res["ids"], "nope"]})).json()
        assert d["count"] == 2
        assert (await c.get("/api/v1/inbox", headers=h)).json()["count"] == 2


async def test_inbox_ask_round_trips_through_the_card_notice(parts):
    from personal_claude_assistant.core.interfaces import Card

    ch, _, _ = parts
    card = Card(title="Email: Done", data={"notice": {"kind": "report", "inbox_ask": False}})
    await ch.send_actions(USER, "Email: Done", ["Reply"], nop, card=card, timeout=LONG)
    m = ch.log.history(USER, None, 1)[-1]
    assert m["body"]["notice"]["inbox_ask"] is False
    assert build_inbox(ch, [])["count"] == 0
