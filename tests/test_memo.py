"""Voice memo to tasks: trigger rules, answer parsing, the confirm card, partial save, discard, restart."""

import json
from contextlib import asynccontextmanager
from datetime import datetime

import pytest

from personal_claude_assistant.core.actions import ActionRegistry, registry, set_registry
from personal_claude_assistant.core.interfaces import IncomingMessage
from personal_claude_assistant.memo.feature import MemoFeature
from personal_claude_assistant.memo.service import MemoService
from personal_claude_assistant.memo.split import is_memo, parse_items, strip_prefix
from personal_claude_assistant.todos.store import TodoStore

NOW = datetime(2026, 12, 11, 10, 0)
ANSWER = json.dumps(
    {
        "items": [
            {"type": "todo", "text": "Call the plumber"},
            {"type": "shopping", "text": "Milk", "qty": "2 l"},
            {"type": "event", "text": "Dentist", "when": "2026-12-15 09:30"},
            {"type": "reminder", "text": "Take out the trash", "when": "2026-12-12 08:00"},
            {"type": "note", "text": "Idea: a garden shed"},
        ]
    }
)


class Chan:
    """Records cards; `durable` ids are kept so a click can be replayed without the live callback."""

    name = "fake"

    def __init__(self) -> None:
        self.cards: list[tuple[str, dict, dict]] = []
        self.sent: list[str] = []
        self.live: dict[str, object] = {}

    async def send(self, msg):
        self.sent.append(msg.text)
        return ["1"]

    async def send_actions(self, chat_id, text, actions, on_action, durable=None, **kw):
        self.cards.append((text, durable or {}, kw))
        self.live = {a: (lambda a=a: on_action(a)) for a in actions}
        return ["2"]

    @asynccontextmanager
    async def typing(self, chat_id):
        yield


class Kitchen:
    def __init__(self) -> None:
        self.added: list[tuple] = []
        self.store = self

    def shopping_add(self, name, qty=None, unit=None):
        self.added.append((name, qty, unit))


@pytest.fixture(autouse=True)
def fresh_registry():
    set_registry(ActionRegistry())
    yield
    set_registry(None)


@pytest.fixture
def env(tmp_path):
    chan, kitchen = Chan(), Kitchen()
    todos = TodoStore(tmp_path / "t.db")
    asked: list[str] = []

    async def ask(prompt: str) -> str:
        asked.append(prompt)
        return ANSWER

    svc = MemoService(ask, {"fake": chan}, todos, tmp_path, kitchen, None, clock=lambda: NOW)
    return svc, chan, todos, kitchen, tmp_path, asked


# -- trigger rules -------------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("text", "voice", "secs", "expected"),
    [
        ("buy milk", True, 5, False),
        ("buy milk", True, 25, True),
        ("buy milk", False, 60, False),  # typed text is never a memo
        ("Memo: buy milk", True, 3, True),
        ("Notiz Milch kaufen", True, 3, True),
        ("memorize this", True, 3, False),
        ("word " * 60, True, 0, True),  # no duration reported: long transcript
        ("short one", True, 0, False),
        ("", True, 30, False),
    ],
)
def test_is_memo(text, voice, secs, expected):
    assert is_memo(text, voice, secs) is expected


def test_strip_prefix():
    assert strip_prefix("Memo: buy milk") == "buy milk"
    assert strip_prefix("Notiz, Milch") == "Milch"
    assert strip_prefix("buy milk") == "buy milk"


# -- schema parsing ------------------------------------------------------------------------------
def test_parse_items_valid_and_junk():
    raw = "```json\n" + ANSWER + "\n```"
    items = parse_items(raw)
    assert [i.type for i in items] == ["todo", "shopping", "event", "reminder", "note"]
    assert items[1].qty == "2 l" and items[2].when == "2026-12-15 09:30"
    bad = json.dumps(
        [
            {"type": "nope", "text": "x"},
            {"type": "todo", "text": " "},
            {"type": "event", "text": "a", "when": "soon"},
        ]
    )
    out = parse_items(bad)
    assert [(i.type, i.when) for i in out] == [("event", None)]
    assert parse_items("no json here") == [] and parse_items(None) == []
    assert len(parse_items(ANSWER, limit=2)) == 2


# -- the flow ------------------------------------------------------------------------------------
async def test_nothing_saved_before_confirm(env):
    svc, chan, todos, kitchen, tmp, asked = env
    assert await svc.propose(chan, "c", "transcript text")
    assert "transcript text" in asked[0]
    assert todos.list() == [] and kitchen.added == []
    text, durable, _ = chan.cards[0]
    assert "5" in text and "Save selected (5)" in durable and "Discard" in durable


async def test_partial_selection_saves_only_selected(env):
    svc, chan, todos, kitchen, tmp, _ = env
    await svc.propose(chan, "c", "t")
    await chan.live["✓ 1"]()  # switch the first item off: a new card is posted
    assert todos.list() == []
    await chan.live["✓ 2"]()  # and the shopping item off
    assert len(chan.cards) == 3
    await chan.live["Save selected (3)"]()
    texts = {t.text for t in todos.list()}
    assert texts == {"Take out the trash", "Dentist (2026-12-15 09:30)"}  # no calendar: appointment -> todo
    assert kitchen.added == []
    assert [t for t in todos.list() if t.text == "Take out the trash"][0].due == "2026-12-12 08:00"
    assert "Call the plumber" not in texts
    assert (tmp / "memory").exists()  # the note went to the daily notes
    assert "Saved 3" in chan.sent[-1]


async def test_save_all_routes_each_type(env):
    svc, chan, todos, kitchen, _, _ = env
    await svc.propose(chan, "c", "t")
    await chan.live["Save selected (5)"]()
    assert kitchen.added == [("Milk", 2.0, "l")]
    assert "Call the plumber" in {t.text for t in todos.list()}


async def test_failed_item_is_named_in_chat_but_not_in_the_log(env, caplog):
    from personal_claude_assistant.memo.split import MemoItem

    svc, _, _, kitchen, _, _ = env

    def boom(name, qty=None, unit=None):
        raise RuntimeError(f"cannot store {name}")

    kitchen.shopping_add = boom
    with caplog.at_level("WARNING"):
        out = await svc.save([MemoItem("shopping", "Secret gift for Sam", None, None)])
    assert "Could not save: Secret gift for Sam" in out
    assert "could not save a shopping item: RuntimeError" in caplog.text and "Sam" not in caplog.text


async def test_discard_saves_nothing_and_closes_card(env):
    svc, chan, todos, kitchen, _, _ = env
    await svc.propose(chan, "c", "t")
    await chan.live["Discard"]()
    assert todos.list() == [] and kitchen.added == []
    await chan.live["Save selected (5)"]()  # closed with the group: no write
    assert todos.list() == []


async def test_calendar_event_uses_calendar_add(env, monkeypatch):
    svc, chan, todos, *_ = env
    calls = []

    async def fake_add(client, args, confirm):
        calls.append((client, args, confirm))
        return "Added [x]."

    monkeypatch.setattr("personal_claude_assistant.tools.calendar.calendar_add", fake_add)
    svc.calendar = "CAL"
    await svc._save_one(parse_items(ANSWER)[2])
    assert calls == [("CAL", {"title": "Dentist", "start": "2026-12-15 09:30", "confirm": True}, None)]


async def test_button_works_after_restart(env, tmp_path):
    svc, chan, todos, kitchen, _, _ = env
    await svc.propose(chan, "c", "t")
    _, durable, _ = chan.cards[0]
    # a new process: the registry is reopened from disk and the service re-registers its handlers
    db = tmp_path / "actions.db"
    old = registry()
    reg = ActionRegistry(db)
    for row in old._db.execute("SELECT id, kind, payload, grp, once, created, expires FROM actions"):
        reg._db.execute("INSERT INTO actions VALUES (?,?,?,?,?,?,?,NULL)", row)
    reg._db.commit()
    set_registry(reg)
    chan2 = Chan()
    todos2 = TodoStore(tmp_path / "t2.db")
    MemoService(None, {"fake": chan2}, todos2, tmp_path, Kitchen(), None)
    assert await reg.run(durable["Save selected (5)"]) == "ok"
    assert len(todos2.list()) == 3  # todo, reminder, appointment (no calendar); shopping/note go elsewhere
    assert await reg.run(durable["Discard"]) == "used"


# -- the feature: intercept + command ------------------------------------------------------------
async def test_split_call_carries_no_persona_or_memory():
    calls = []

    class Agent:
        async def oneshot(self, prompt, **kw):
            calls.append(kw)
            return ANSWER

    f = MemoFeature()
    f.ctx = type("C", (), {"agent": Agent()})()
    assert await f._ask("split this") == ANSWER
    assert calls[0]["minimal"] is True and calls[0]["source"] == "memo"


async def test_feature_intercept_and_command(env):
    svc, chan, todos, *_ = env
    f = MemoFeature()
    f.svc = svc
    f.ctx = type("C", (), {"channels": {"fake": chan}})()
    memo = f.intercepts()[0]
    short = IncomingMessage("fake", "c", "u", "buy milk", voice=True, voice_seconds=4)
    assert await memo(short) is None and chan.cards == []
    long = IncomingMessage("fake", "c", "u", "buy milk and so on", voice=True, voice_seconds=40)
    assert await memo(long) == "" and len(chan.cards) == 1
    typed = IncomingMessage("fake", "c", "u", "memo: x", voice=False, voice_seconds=40)
    assert await memo(typed) is None
    cmd = f.commands()["memo"]
    assert "voice message" in await cmd(typed, "")
    assert await cmd(typed, "buy milk") == "" and len(chan.cards) == 2


async def test_unusable_answer_falls_through(env):
    svc, chan, *_ = env

    async def junk(prompt):
        return "sorry"

    svc.ask = junk
    f = MemoFeature()
    f.svc, f.ctx = svc, type("C", (), {"channels": {"fake": chan}})()
    msg = IncomingMessage("fake", "c", "u", "memo hello", voice=True)
    assert await f.intercepts()[0](msg) is None and chan.cards == []
