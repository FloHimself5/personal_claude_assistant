"""Discord slash commands: text mapping, enabled filtering, ephemeral set, interaction replies (fakes)."""

from __future__ import annotations

from types import SimpleNamespace

import discord
from discord import app_commands

from personal_claude_assistant.channels.discord_ch import DiscordChannel
from personal_claude_assistant.channels.discord_commands import (
    build_commands,
    command_text,
    filter_choices,
    num,
)
from personal_claude_assistant.config import DiscordConfig
from personal_claude_assistant.core.interfaces import OutgoingMessage

ALL = [
    "new", "reset", "model", "status", "help", "todos", "done", "routines", "routine", "credits",
    "portfolio", "football", "calendar", "context", "tasks", "cancel", "rules", "doctor", "errors",
]  # fmt: skip


def build(enabled=ALL, suggest=None):
    calls: list[tuple[str, bool]] = []

    async def run(interaction, text, ephemeral):
        calls.append((text, ephemeral))

    cmds = {c.name: c for c in build_commands(enabled, run, suggest)}
    return cmds, calls


def sub(group: app_commands.Group, name: str) -> app_commands.Command:
    cmd = group.get_command(name)
    assert isinstance(cmd, app_commands.Command)
    return cmd


def test_helpers():
    assert num(2.0) == "2" and num(1.5) == "1.5" and num(0.25) == "0.25"
    assert command_text("credits", "add", "5", None, " ") == "/credits add 5"
    items = [("1", "#1 Buy milk"), ("2", "#2 Call bank")]
    assert filter_choices(items, "bank") == [("2", "#2 Call bank")]
    assert filter_choices(items, "") == items
    assert len(filter_choices([(str(i), str(i)) for i in range(40)], "")) == 25


def test_only_enabled_router_commands_are_registered():
    cmds, _ = build(["help", "status", "new", "model"])
    assert set(cmds) == {"help", "status", "new", "model"}
    cmds, _ = build(ALL)
    assert {"portfolio", "calendar", "credits", "context", "routine", "done", "cancel", "doctor"} <= set(cmds)
    assert "reset" not in cmds  # alias only


async def test_errors_slash_maps_hours():
    cmds, calls = build()
    i = SimpleNamespace(user=SimpleNamespace(id=1))
    await cmds["errors"].callback(i)
    await cmds["errors"].callback(i, hours=6)
    assert calls == [("/errors", True), ("/errors 6", True)]


async def test_param_to_text_mapping():
    cmds, calls = build()
    i = SimpleNamespace(user=SimpleNamespace(id=1))
    await sub(cmds["portfolio"], "buy").callback(i, symbol="AAPL", quantity=2.0, price=150.5)
    await sub(cmds["portfolio"], "show").callback(i)
    await sub(cmds["portfolio"], "remove").callback(i, symbol="AAPL")
    await sub(cmds["credits"], "add").callback(i, amount=10.0, note="topup Dec")
    await sub(cmds["credits"], "undo").callback(i)
    await sub(cmds["context"], "off").callback(i)
    await sub(cmds["routine"], "run").callback(i, name="briefing")
    await cmds["calendar"].callback(i, when="week")
    await cmds["done"].callback(i, todo="7")
    await cmds["model"].callback(i, alias=None)
    await cmds["status"].callback(i)
    assert calls == [
        ("/portfolio buy AAPL 2 150.5", False),
        ("/portfolio", False),
        ("/portfolio remove AAPL", False),
        ("/credits add 10 topup Dec", True),
        ("/credits undo", True),
        ("/context off", False),
        ("/routine run briefing", False),
        ("/calendar week", False),
        ("/done 7", False),
        ("/model", False),
        ("/status", True),
    ]


async def test_autocomplete_only_when_source_given_and_allowed():
    cmds, _ = build(suggest={"done": lambda: [("3", "#3 Taxes"), ("4", "#4 Gym")]})
    done = cmds["done"]
    assert done._params["todo"].autocomplete is not None
    assert sub(cmds["portfolio"], "buy")._params["symbol"].autocomplete is None
    ac = done._params["todo"].autocomplete
    got = await ac(SimpleNamespace(user=SimpleNamespace(id=1)), "tax")
    assert [(c.value, c.name) for c in got] == [("3", "#3 Taxes")]

    cmds2 = {
        c.name: c for c in build_commands(["done"], None, {"done": lambda: [("3", "x")]}, lambda u: False)
    }
    assert (
        await cmds2["done"]._params["todo"].autocomplete(SimpleNamespace(user=SimpleNamespace(id=9)), "")
        == []
    )


# --- channel: slash text goes through the normal handler, replies via the interaction ----------------


class FakeResponse:
    def __init__(self):
        self.deferred: dict | None = None
        self.messages: list[tuple[str, bool]] = []

    async def defer(self, **kw):
        self.deferred = kw

    async def send_message(self, text, ephemeral=False):
        self.messages.append((text, ephemeral))


class FakeFollowup:
    def __init__(self):
        self.sent: list[tuple[str, bool]] = []

    async def send(self, text, ephemeral=False, wait=False):
        self.sent.append((text, ephemeral))
        return SimpleNamespace(id=len(self.sent))


def fake_interaction(user_id=1):
    return SimpleNamespace(
        id=99,
        user=SimpleNamespace(id=user_id, display_name="me"),
        channel=None,
        channel_id=5,
        response=FakeResponse(),
        followup=FakeFollowup(),
    )


def make_channel():
    ch = DiscordChannel("token", DiscordConfig(allowed_users=[1]))
    seen = []

    async def handler(msg):
        seen.append(msg)
        await ch.send(OutgoingMessage(chat_id=msg.chat_id, text=f"ok {msg.text}", reply_to=msg.message_id))

    ch._on_message = handler
    return ch, seen


async def test_slash_runs_through_handler_and_replies_via_followup():
    ch, seen = make_channel()
    it = fake_interaction()
    await ch._run_slash(it, "/status", True)
    assert seen[0].text == "/status" and seen[0].user_id == "1" and seen[0].chat_id == "5"
    assert it.response.deferred == {"ephemeral": True, "thinking": True}
    assert it.followup.sent == [("ok /status", True)]
    assert ch._interactions == {}


async def test_slash_rejects_strangers_and_acks_silent_handlers():
    ch, seen = make_channel()
    it = fake_interaction(user_id=2)
    await ch._run_slash(it, "/todos", False)
    assert seen == [] and it.response.messages == [("Not for you.", True)]

    async def silent(msg):
        return None

    ch._on_message = silent
    it = fake_interaction()
    await ch._run_slash(it, "/todos", False)
    assert it.followup.sent == [("Done.", False)]


async def test_slash_failure_logs_only_the_command_word(caplog):
    ch, _ = make_channel()

    async def boom(msg):
        raise RuntimeError("down")

    ch._on_message = boom
    it = fake_interaction()
    with caplog.at_level("ERROR"):
        await ch._run_slash(it, "/tell anna the surprise is on friday", False)
    assert it.followup.sent == [("Something went wrong.", False)]
    logged = " ".join(r.getMessage() for r in caplog.records)
    assert "/tell" in logged and "surprise" not in logged and "anna" not in logged


def test_slash_setup_respects_flag():
    ch = DiscordChannel("token", DiscordConfig(allowed_users=[1], slash_commands=False))
    ch.setup_slash_commands(["help", "portfolio"])
    assert ch.tree.get_commands() == []
    ch = DiscordChannel("token", DiscordConfig(allowed_users=[1]))
    ch.setup_slash_commands(["help", "portfolio"])
    assert {c.name for c in ch.tree.get_commands()} == {"help", "portfolio"}


def test_slash_suggestions_from_router_stores():
    from personal_claude_assistant.main import slash_suggestions

    todos = SimpleNamespace(list=lambda status: [SimpleNamespace(id=3, text="Taxes")])
    pstore = SimpleNamespace(list=lambda: [SimpleNamespace(symbol="AAPL", name="Apple")])
    router = SimpleNamespace(
        todo_store=todos, bridge=None, portfolio=SimpleNamespace(store=pstore), routines=None
    )
    s = slash_suggestions(router)
    assert set(s) == {"done", "portfolio"}
    assert s["done"]() == [("3", "#3 Taxes")] and s["portfolio"]() == [("AAPL", "AAPL Apple")]


def test_command_param_types():
    cmds, _ = build()
    when = cmds["calendar"]._params["when"]
    assert [c.value for c in when.choices] == ["today", "tomorrow", "week"] and not when.required
    assert not sub(cmds["credits"], "add")._params["note"].required
    assert sub(cmds["portfolio"], "buy")._params["quantity"].type == discord.AppCommandOptionType.number
