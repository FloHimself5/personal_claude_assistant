"""Messages share point: two instances on one messages.db, timed delivery, receipts, buttons, wiring."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from personal_claude_assistant.config import load_settings
from personal_claude_assistant.instances import registry, share
from personal_claude_assistant.instances.registry import Instance
from personal_claude_assistant.messages.commands import run_tell
from personal_claude_assistant.messages.service import MessageService
from personal_claude_assistant.messages.store import MessageStore, iso


class Posts:
    """Fake notify ``send``: records posts, returns an id."""

    def __init__(self) -> None:
        self.posts: list[dict] = []

    async def __call__(self, text, actions=None, **kw):
        self.posts.append({"text": text, "actions": actions or {}, **kw})
        return [str(len(self.posts))]

    def texts(self) -> list[str]:
        return [p["text"] for p in self.posts]


MEMBERS = {"alice": "Alice", "bob": "Robert"}


@pytest.fixture
def pair(tmp_path):
    db = tmp_path / "shared" / "messages" / "messages.db"
    pa, pb = Posts(), Posts()
    a = MessageService(MessageStore(db), "alice", MEMBERS, pa)
    b = MessageService(MessageStore(db), "bob", MEMBERS, pb)
    yield a, b, pa, pb
    a.store.close()
    b.store.close()


async def test_send_deliver_read_receipts(pair):
    a, b, pa, pb = pair
    _, conf = a.send("Robert", "Dinner at 7?")
    assert conf == "Sent to Robert."
    await a.poll_once()
    assert pa.posts == []  # not delivered yet: no receipt

    await b.poll_once()
    (post,) = pb.posts
    assert post["text"] == "💬 From Alice: Dinner at 7?"
    assert post["card"].title == "💬 From Alice" and post["card"].subtitle == "Dinner at 7?"
    assert [x.label for x in post["card"].buttons] == ["👍", "Got it"]
    assert set(post["actions"]) == {"👍", "Got it"} and post["once"] is True
    await b.poll_once()
    assert len(pb.posts) == 1  # delivered once

    await a.poll_once()
    assert pa.texts() == ["✓ delivered to Robert · Dinner at 7?"]
    assert pa.posts[0]["importance"] == "low" and pa.posts[0]["card"].kind == "quiet"

    await b.seen()  # Bob's next chat message
    await a.poll_once()
    assert pa.texts()[-1] == "👁 read by Robert · Dinner at 7?"
    await a.poll_once()
    assert len(pa.posts) == 2


async def test_button_reply(pair):
    a, b, pa, pb = pair
    msg, _ = a.send("bob", "Can you buy milk?")
    await b.poll_once()
    await pb.posts[0]["actions"]["Got it"]()
    await pb.posts[0]["actions"]["Got it"]()  # second click: no second reply
    assert a.store.get(msg.id).read_at is not None
    await a.poll_once()
    acks = [t for t in pa.texts() if t.startswith("💬")]
    assert acks == ["💬 From Robert: Got it"]
    ack_post = next(p for p in pa.posts if p["text"].startswith("💬"))
    assert ack_post["card"].buttons == [] and ack_post["card"].footer == "↩ Can you buy milk?"
    assert any(t.startswith("👁 read by Robert") for t in pa.texts())
    await b.poll_once()
    assert not any("Got it" in t for t in pb.texts()[1:])  # no receipts for the quick reply itself


async def test_free_text_reply_to(pair):
    a, b, pa, pb = pair
    msg, _ = a.send("bob", "Movie tonight?")
    await b.poll_once()
    _, conf = b.send(None, "Sure, 8pm", reply_to=msg.id)
    assert conf == "Sent to Alice." and a.store.get(msg.id).read_at is not None
    await a.poll_once()
    card = next(p["card"] for p in pa.posts if p["text"].startswith("💬"))
    assert card.subtitle == "Sure, 8pm" and card.footer == "↩ Movie tonight?"
    assert "#" in b.recent_text() and "from Alice" in b.recent_text()


async def test_reply_sent_to_a_third_member_does_not_quote_the_original(tmp_path):
    """Carol writes to Alice; Alice answers with `reply_to` but addressed to Bob: Bob's card must not
    show what Carol wrote to Alice."""
    db = tmp_path / "shared" / "messages" / "messages.db"
    members = {**MEMBERS, "carol": "Carol"}
    pa, pb, pc = Posts(), Posts(), Posts()
    a, b, c = (
        MessageService(MessageStore(db), n, members, p)
        for n, p in (("alice", pa), ("bob", pb), ("carol", pc))
    )
    try:
        secret, _ = c.send("alice", "Surprise party for Robert on Friday")
        await a.poll_once()
        a.send("bob", "Are you free on Friday?", reply_to=secret.id)
        await b.poll_once()
        (post,) = pb.posts
        assert post["card"].subtitle == "Are you free on Friday?" and post["card"].footer == ""
        assert "Surprise" not in str(pb.posts)
        # the ordinary case still quotes: Alice answers Carol
        a.send(None, "Count me in", reply_to=secret.id)
        await c.poll_once()
        card = next(p["card"] for p in pc.posts if p["text"].startswith("💬"))
        assert card.footer == "↩ Surprise party for Robert on Friday"
    finally:
        for s in (a, b, c):
            s.store.close()


async def test_timed_delivery(pair):
    a, b, pa, pb = pair
    at = (datetime.now().astimezone() + timedelta(hours=2)).replace(second=0, microsecond=0)
    _, conf = a.send("bob", "Take the cake out", at=at.replace(tzinfo=None).isoformat())
    assert conf.startswith("Scheduled for Robert at ")
    await b.poll_once()
    assert pb.posts == []
    await b.poll_once(now=iso(datetime.now(UTC) + timedelta(hours=3)))
    assert pb.texts() == ["💬 From Alice: Take the cake out"]
    with pytest.raises(ValueError):
        a.send("bob", "x", at="tomorrow-ish")


def test_recipient_matching(pair):
    a, *_ = pair
    assert a.resolve("BOB") == a.resolve("robert") == a.resolve("@Robert") == "bob"
    with pytest.raises(LookupError, match="unknown recipient"):
        a.resolve("carol")
    with pytest.raises(LookupError, match="this Jarvis"):
        a.resolve("alice")


def test_tell_command(pair):
    a, b, *_ = pair
    assert "Robert (bob)" in run_tell(a, "")
    assert run_tell(a, "robert hello there") == "Sent to Robert."
    assert b.store.due("bob")[0].text == "hello there"
    assert run_tell(a, "carol hi").startswith("Error: unknown recipient")
    assert run_tell(a, "bob").startswith("Usage")


async def test_no_channel_retries(tmp_path):
    db = tmp_path / "m.db"
    a = MessageService(MessageStore(db), "alice", MEMBERS)
    calls = []

    async def none(text, actions=None, **kw):
        calls.append(text)
        return []

    b = MessageService(MessageStore(db), "bob", MEMBERS, none)
    a.send("bob", "hi")
    await b.poll_once()
    await b.poll_once()
    assert len(calls) == 2 and b.store.due("bob")  # still undelivered


# --- wiring + share point --------------------------------------------------------------------------


def _home(root: Path, name: str) -> Path:
    home = root / "instances" / name
    (home / "data").mkdir(parents=True)
    (home / "config.yaml").write_text("agent: {workspace: workspace}\n")
    return home


def test_members_get_tools_non_members_not(tmp_path, monkeypatch):
    from personal_claude_assistant.messages.tools import NAMES, messages_prompt
    from personal_claude_assistant.wiring.services import _make_messages, _messages_servers

    root = tmp_path / "root"
    monkeypatch.setenv("JARVIS_ROOT", str(root))
    registry.save(
        [Instance("alice", 8787), Instance("bob", 8788, person="Robert"), Instance("carol", 8789)],
        root,
        shared={"messages": ["alice", "bob"]},
    )
    homes = {n: _home(root, n) for n in ("alice", "bob", "carol")}
    assert registry.find("bob", root).display_name == "Robert"
    assert "person" not in (root / "instances.yaml").read_text().split("bob")[0]

    def settings(name):
        monkeypatch.setenv("JARVIS_HOME", str(homes[name]))
        return load_settings("config.yaml")

    sa, sc = settings("alice"), settings("carol")
    assert sa.messages.db == root.resolve() / "shared" / "messages" / "messages.db"
    assert sc.messages.db is None
    assert _make_messages(sc, None) is None and _messages_servers(None) == {}
    svc = _make_messages(sa, None)
    assert svc.others == {"bob": "Robert"}
    assert "Robert (bob)" in messages_prompt(svc)
    server, names = _messages_servers(svc)["messages"]
    assert names == NAMES and "mcp__messages__send_message" in names
    svc.store.close()


def test_share_messages_registry_and_dir(tmp_path):
    root = tmp_path / "root"
    registry.save([Instance("alice", 8787), Instance("bob", 8788)], root)
    for n in ("alice", "bob"):
        _home(root, n)

    class Svc:
        def __init__(self, loaded: bool) -> None:
            self._loaded = loaded

        def loaded(self) -> bool:
            return self._loaded

    out: list[str] = []
    assert (
        share.run(
            "messages",
            ["alice", "bob"],
            root,
            do_apply=False,
            restart=False,
            service=lambda n: Svc(False),
            echo=out.append,
        )
        == 0
    )
    assert "dry run" in out[-1] and registry.load_shared(root) == {}
    out.clear()
    rc = share.run(
        "messages",
        ["alice", "bob"],
        root,
        do_apply=True,
        restart=False,
        service=lambda n: Svc(True),
        echo=out.append,
    )
    assert rc == 0  # running members need no stop: no data moves
    assert registry.load_shared(root) == {"messages": ["alice", "bob"]}
    assert (root / "shared" / "messages").is_dir()
    assert any("restart them to enable" in line for line in out)


async def test_router_tell_and_read_hook(pair):
    from test_core import FakeAgent, FakeChannel, msg

    from personal_claude_assistant.core.router import Router
    from personal_claude_assistant.messages.commands import tell_command

    a, b, _pa, _pb = pair
    first, _ = a.send("bob", "Ping")
    await b.poll_once()
    ch = FakeChannel()
    router = Router(FakeAgent(), {"fake": ch}, {"fake": {"1"}})
    router.commands["tell"] = tell_command(b)
    router.incoming_hooks.append(b.seen)
    await router.handle(msg("/tell alice pong"))
    assert ch.sent[-1].text == "Sent to Alice."
    assert b.store.get(first.id).read_at is not None
    assert a.store.due("alice")[0].text == "pong"
    await router.handle(msg("hi", user="2"))  # not allowed: no hook


# --- todos for another member --------------------------------------------------------------------


@pytest.fixture
def todo_pair(tmp_path):
    from personal_claude_assistant.todos.store import TodoStore

    db = tmp_path / "shared" / "messages" / "messages.db"
    pa, pb = Posts(), Posts()
    ta, tb = TodoStore(tmp_path / "a" / "state.db"), TodoStore(tmp_path / "b" / "state.db")
    a = MessageService(MessageStore(db), "alice", MEMBERS, pa, todos=ta)
    b = MessageService(MessageStore(db), "bob", MEMBERS, pb, todos=tb)
    yield a, b, pa, pb
    for x in (a.store, b.store, ta, tb):
        x.close()


async def test_todo_for_member(todo_pair):
    from personal_claude_assistant.todos.format import format_compact

    a, b, pa, pb = todo_pair
    _, conf = a.add_todo_for("Robert", "Buy milk", due="2026-12-12")
    assert conf == "Sent to Robert's todo list."
    assert b.todos.list() == []  # only the recipient's poller writes its store

    await b.poll_once()
    (todo,) = b.todos.list()
    assert todo.text == "Buy milk (from Alice)" and todo.due == "2026-12-12"
    assert "(from Alice)" in format_compact(b.todos.list())
    assert a.todos.list() == []
    (note,) = pb.posts
    assert note["text"] == "📝 Alice added: Buy milk (due 2026-12-12)"
    assert note["importance"] == "low" and note["card"].kind == "quiet" and not note["card"].buttons
    await b.poll_once()
    assert len(b.todos.list()) == 1 and len(pb.posts) == 1  # applied once

    await a.poll_once()
    assert pa.texts() == ["✓ on Robert's todo list · Buy milk"]
    await b.seen()
    await a.poll_once()
    assert len(pa.posts) == 1  # no "read by" line for todos
    assert "[todo]" in a.recent_text()


async def test_rejected_family_todo_is_answered_not_raised(todo_pair):
    a, b, pa, pb = todo_pair
    a.add_todo_for("Robert", "Idea: a robot vacuum for the hall")
    await b.poll_once()  # must not raise TodoRejected
    assert b.todos.list() == []
    (note,) = pb.posts
    assert "Not added to the list" in note["text"]
    await b.poll_once()
    assert len(pb.posts) == 1  # delivered once, not retried


async def test_todo_for_command_and_errors(todo_pair):
    from personal_claude_assistant.messages.commands import run_todo_for
    from personal_claude_assistant.messages.tools import NAMES

    a, b, _pa, _pb = todo_pair
    assert "mcp__messages__add_todo_for" in NAMES
    assert run_todo_for(a, "bob Call the plumber") == "Sent to Robert's todo list."
    assert run_todo_for(a, "carol hi").startswith("Error: unknown recipient")  # non-member
    assert run_todo_for(a, "alice hi").startswith("Error: that's this Jarvis")
    assert run_todo_for(a, "bob").startswith("Usage")
    assert run_todo_for(a, "").startswith("Members: Robert (bob)")
    with pytest.raises(ValueError):
        a.add_todo_for("bob", "x", due="tomorrow")
    await b.poll_once()
    assert [t.text for t in b.todos.list()] == ["Call the plumber (from Alice)"]


async def test_todo_without_store_stays_pending(tmp_path):
    db = tmp_path / "m.db"
    a = MessageService(MessageStore(db), "alice", MEMBERS)
    b = MessageService(MessageStore(db), "bob", MEMBERS, Posts())
    msg, _ = a.add_todo_for("bob", "Later")
    a.send("bob", "and a text")
    await b.poll_once()
    assert b.store.get(msg.id).delivered_at is None
    assert [m.kind for m in b.store.due("bob")] == ["todo"]  # the text was still delivered


def test_migrates_old_messages_db(tmp_path):
    import sqlite3

    db = tmp_path / "old.db"
    con = sqlite3.connect(db)
    con.executescript(
        "CREATE TABLE messages (id INTEGER PRIMARY KEY AUTOINCREMENT, from_instance TEXT NOT NULL, "
        "to_instance TEXT NOT NULL, text TEXT NOT NULL, created TEXT NOT NULL, deliver_at TEXT, "
        "delivered_at TEXT, read_at TEXT, reply_to INTEGER, delivered_noted INTEGER NOT NULL DEFAULT 0, "
        "read_noted INTEGER NOT NULL DEFAULT 0);"
        "INSERT INTO messages (from_instance, to_instance, text, created) "
        "VALUES ('alice', 'bob', 'old', '2026-01-01T00:00:00+00:00');"
    )
    con.commit()
    con.close()
    store = MessageStore(db)
    old = store.get(1)
    assert old.kind == "text" and old.due is None and old.text == "old"
    new = store.add("alice", "bob", "Milk", kind="todo", due="2026-12-12")
    assert (new.kind, new.due) == ("todo", "2026-12-12")
    store.close()
    MessageStore(db).close()  # re-opening an already migrated db is a no-op


async def test_message_tools_report_errors_instead_of_raising(pair):
    from personal_claude_assistant.messages.tools import messages_tools

    a, _b, _pa, _pb = pair
    tools = {t.name: t.handler for t in messages_tools(a)}
    send = next(h for n, h in tools.items() if n.endswith("send_message"))
    todo = next(h for n, h in tools.items() if n.endswith("add_todo_for"))

    async def text(h, args):
        return (await h(args))["content"][0]["text"]

    assert (await text(send, {"to": "nobody", "text": "hi"})).startswith("Error:")
    assert (await text(send, {"to": "bob", "text": "hi", "reply_to": "abc"})).startswith("Error:")
    assert (await text(todo, {"to": "nobody", "text": "milk"})).startswith("Error:")


async def test_recent_messages_tool_bounds_the_limit(pair):
    from personal_claude_assistant.messages import tools as mt

    a, _b, _pa, _pb = pair
    for i in range(mt.RECENT_MAX + 5):
        a.send("bob", f"note {i}", None, None)
    recent = next(t.handler for t in mt.messages_tools(a) if t.name.endswith("recent_messages"))

    async def lines(args):
        return (await recent(args))["content"][0]["text"].splitlines()

    assert len(await lines({})) == mt.RECENT_DEFAULT
    assert len(await lines({"limit": "many"})) == mt.RECENT_DEFAULT  # was a ValueError out of the tool
    assert len(await lines({"limit": 3})) == 3
    assert len(await lines({"limit": 100000})) == mt.RECENT_MAX
    assert len(await lines({"limit": -1})) == 1  # was every message ever (SQLite: LIMIT -1 = no limit)


async def test_message_in_quiet_hours_waits_once_and_arrives_as_its_card(tmp_path):
    """The gate used to take a fresh copy on every poll: hundreds of digest lines for one message."""
    from fakes import FakeChannel

    from personal_claude_assistant.core.notice import make_notice
    from personal_claude_assistant.core.noticegate import NoticeGate
    from personal_claude_assistant.core.notify import Notify

    now = [datetime(2026, 12, 22, 23, 0).astimezone()]
    ch = FakeChannel()
    notify = Notify({ch.name: ch}, ch.name, lambda: {ch.name: "1"})
    gate = notify.gate = NoticeGate(tmp_path / "n.db", "22:00-07:00", [], clock=lambda: now[0])
    store = MessageStore(tmp_path / "messages.db")
    svc = MessageService(store, "alice", MEMBERS, notify.send)
    svc.held = lambda kind, tier: bool(gate.holds(make_notice(kind, tier), True))
    store.add("bob", "alice", "see you at eight")
    store.add("bob", "alice", "disk is full", kind="system")
    for _ in range(3):
        await svc.poll_once()
    assert gate.pending() == [] and len(store.due("alice")) == 2
    now[0] = datetime(2026, 12, 23, 7, 0).astimezone()
    await svc.poll_once()
    await svc.poll_once()
    assert store.due("alice") == []
    assert [a[0].split("\n")[0] for a in ch.actions] == ["💬 From Robert: see you at eight"]
    assert [m.text for m in ch.sent] == ["Robert's Jarvis: disk is full"]
