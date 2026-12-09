from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path

from personal_claude_assistant.channels.text import split_message
from personal_claude_assistant.config import load_settings
from personal_claude_assistant.core.agent import AgentReply
from personal_claude_assistant.core.guard import check_tool_input, make_workspace_guard
from personal_claude_assistant.core.interfaces import IncomingMessage, OutgoingMessage
from personal_claude_assistant.core.prompt import build_system_prompt
from personal_claude_assistant.core.router import Router

# --- split_message -----------------------------------------------------------------------------


def test_split_short_text_is_one_chunk():
    assert split_message("hello") == ["hello"]
    assert split_message("   ") == []


def test_split_respects_limit_and_keeps_content():
    text = "\n\n".join(f"Paragraph {i} " + "word " * 40 for i in range(30))
    chunks = split_message(text, 500)
    assert all(len(c) <= 500 for c in chunks)
    assert "".join(chunks).replace("\n", "").replace(" ", "") == text.replace("\n", "").replace(" ", "")


def test_split_keeps_code_fences_balanced():
    code = "```python\n" + "\n".join(f"x{i} = {i}" for i in range(200)) + "\n```"
    chunks = split_message("Intro\n\n" + code, 300)
    assert len(chunks) > 1
    for c in chunks:
        assert len(c) <= 300
        assert c.count("```") % 2 == 0, c
    assert chunks[1].startswith("```python")


def test_split_hard_cuts_long_words():
    chunks = split_message("a" * 4500, 2000)
    assert [len(c) for c in chunks] == [1996, 1996, 508]


# --- guard -------------------------------------------------------------------------------------


def test_guard_allows_inside_and_denies_outside(tmp_path: Path):
    ws = tmp_path / "ws"
    ws.mkdir()
    assert check_tool_input("Read", {"file_path": str(ws / "MEMORY.md")}, ws) is None
    assert check_tool_input("Write", {"file_path": "memory/2026-01-01.md"}, ws) is None
    assert check_tool_input("Grep", {"pattern": "x"}, ws) is None
    assert check_tool_input("Read", {"file_path": "/etc/passwd"}, ws)
    assert check_tool_input("Edit", {"file_path": "../secrets.txt"}, ws)
    assert check_tool_input("Glob", {"pattern": "*", "path": str(tmp_path)}, ws)
    assert check_tool_input("WebFetch", {"url": "https://example.com"}, ws) is None


async def test_guard_hook_output(tmp_path: Path):
    guard = make_workspace_guard(tmp_path)
    ok = await guard({"tool_name": "Read", "tool_input": {"file_path": "a.md"}}, None, None)
    assert ok == {}
    denied = await guard({"tool_name": "Read", "tool_input": {"file_path": "/etc/hosts"}}, None, None)
    assert denied["hookSpecificOutput"]["permissionDecision"] == "deny"


# --- prompt ------------------------------------------------------------------------------------


def test_system_prompt_includes_existing_files_only(tmp_path: Path):
    (tmp_path / "SOUL.md").write_text("Be kind.")
    (tmp_path / "USER.md").write_text("   ")
    prompt = build_system_prompt(
        tmp_path, ["SOUL.md", "USER.md", "MISSING.md"], ["extra"], now=datetime(2026, 1, 2, 9, 30)
    )
    assert '<workspace_file name="SOUL.md">\nBe kind.\n</workspace_file>' in prompt
    assert "USER.md" not in prompt and "MISSING.md" not in prompt
    assert "2026-01-02 09:30" in prompt
    assert prompt.endswith("extra")


# --- config ------------------------------------------------------------------------------------


def test_load_settings_resolves_workspace_and_token(tmp_path: Path, monkeypatch):
    monkeypatch.delenv("DISCORD_TOKEN", raising=False)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    (tmp_path / "config.yaml").write_text(
        "channels:\n  discord:\n    allowed_users: [42]\nagent:\n  workspace: ./ws\n"
    )
    (tmp_path / ".env").write_text("DISCORD_TOKEN=abc\nANTHROPIC_API_KEY=\n")
    s = load_settings(tmp_path / "config.yaml")
    assert s.agent.workspace == (tmp_path / "ws").resolve()
    assert s.channels.discord.allowed_users == [42]
    assert s.discord_token == "abc"
    import os

    assert "ANTHROPIC_API_KEY" not in os.environ
    monkeypatch.delenv("DISCORD_TOKEN", raising=False)


# --- router ------------------------------------------------------------------------------------


class FakeChannel:
    name = "fake"

    def __init__(self):
        self.sent: list[OutgoingMessage] = []

    async def send(self, msg):
        self.sent.append(msg)

    @asynccontextmanager
    async def typing(self, chat_id):
        yield


class FakeAgent:
    def __init__(self):
        self.prompts: list[tuple[str, str]] = []
        self.resets: list[str] = []

    async def run(self, key, prompt):
        self.prompts.append((key, prompt))
        return AgentReply(text=f"echo: {prompt}")

    def reset(self, key):
        self.resets.append(key)

    def status(self, key):
        return "status ok"


def make_router():
    ch, agent = FakeChannel(), FakeAgent()
    return Router(agent, {"fake": ch}, {"fake": {"1"}}), ch, agent


def msg(text, user="1", **kw):
    return IncomingMessage(channel="fake", chat_id="c1", user_id=user, text=text, message_id="m1", **kw)


async def test_router_ignores_strangers():
    router, ch, agent = make_router()
    await router.handle(msg("hi", user="2"))
    assert ch.sent == [] and agent.prompts == []


async def test_router_forwards_to_agent_and_replies():
    router, ch, agent = make_router()
    await router.handle(msg("hi"))
    assert agent.prompts == [("fake:c1", "hi")]
    assert ch.sent[0].text == "echo: hi" and ch.sent[0].reply_to == "m1"


async def test_router_commands():
    router, ch, agent = make_router()
    await router.handle(msg("/new"))
    await router.handle(msg("/status"))
    assert agent.resets == ["fake:c1"]
    assert [m.text for m in ch.sent] == ["Started a fresh conversation.", "status ok"]
    assert agent.prompts == []


async def test_router_unknown_slash_goes_to_agent():
    router, ch, agent = make_router()
    await router.handle(msg("/etc/hosts is a file"))
    assert agent.prompts[0][1] == "/etc/hosts is a file"


def test_main_channel_accepts_int_or_list():
    from personal_claude_assistant.config import DiscordConfig

    assert DiscordConfig(main_channel=5).main_channels == {5}
    assert DiscordConfig(main_channel=[5, 6]).main_channels == {5, 6}
    assert DiscordConfig().main_channels == set()
