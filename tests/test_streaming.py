"""Streamed replies: StreamWriter throttling/splitting/finalizing, router wiring, agent text deltas."""

from contextlib import asynccontextmanager

from claude_agent_sdk import ResultMessage, StreamEvent

import personal_claude_assistant.core.agent as agent_mod
from personal_claude_assistant.config import AgentConfig
from personal_claude_assistant.core.agent import AgentReply, MasterAgent
from personal_claude_assistant.core.interfaces import IncomingMessage
from personal_claude_assistant.core.router import Router
from personal_claude_assistant.core.sessions import SessionStore
from personal_claude_assistant.core.streaming import CURSOR, StreamWriter


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


class EditChannel:
    name = "fake"
    message_limit = 2000

    def __init__(self):
        self.ops: list[tuple] = []
        self.messages: dict[str, str] = {}
        self.typing_open = False
        self.typing_during_first_send: bool | None = None
        self.edit_ok = True

    async def send(self, msg):
        if self.typing_during_first_send is None:
            self.typing_during_first_send = self.typing_open
        mid = str(len(self.messages) + 1)
        self.messages[mid] = msg.text
        self.ops.append(("send", mid, msg.text, msg.reply_to, msg.card))
        return [mid]

    async def edit(self, chat_id, message_id, text):
        self.ops.append(("edit", message_id, text))
        if not self.edit_ok:
            return False
        self.messages[message_id] = text
        return True

    async def delete_message(self, chat_id, message_id):
        self.ops.append(("delete", message_id))
        self.messages.pop(message_id, None)

    @asynccontextmanager
    async def typing(self, chat_id):
        self.typing_open = True
        yield
        self.typing_open = False


def kinds(ch):
    return [op[0] for op in ch.ops]


async def test_tiny_reply_is_not_streamed():
    ch, clock = EditChannel(), Clock()
    w = StreamWriter(ch, "c", clock=clock)
    await w.update("Hi")
    clock.t = 0.3
    await w.update("Hi there!")
    assert ch.ops == []
    assert await w.finish("Hi there!") is False  # caller sends once


async def test_first_send_after_delay_even_if_short():
    ch, clock = EditChannel(), Clock()
    w = StreamWriter(ch, "c", "m0", clock=clock)
    await w.update("Hm")
    clock.t = 0.9
    await w.update("Hmm, ok")
    assert ch.ops == [("send", "1", "Hmm, ok" + CURSOR, "m0", None)]


async def test_edits_are_throttled_and_final_text_exact():
    ch, clock = EditChannel(), Clock()
    w = StreamWriter(ch, "c", clock=clock)
    text = "x" * 50
    await w.update(text)  # >= 40 chars: sent at once
    for _ in range(10):  # 0.1 s apart -> only one edit after 1.2 s
        clock.t += 0.15
        text += " more"
        await w.update(text)
    assert kinds(ch) == ["send", "edit"]
    assert ch.messages["1"].endswith(CURSOR)
    assert await w.finish("final answer, fully written") is True
    assert ch.messages == {"1": "final answer, fully written"}


async def test_long_text_continues_in_new_message():
    ch, clock = EditChannel(), Clock()
    w = StreamWriter(ch, "c", clock=clock)
    para = ("word " * 300).strip()  # ~1500 chars
    await w.update(para)
    clock.t = 2
    await w.update(para + "\n\n" + para)
    assert len(ch.messages) == 2
    assert not ch.messages["1"].endswith(CURSOR) and ch.messages["2"].endswith(CURSOR)
    assert all(len(t) <= 2000 for t in ch.messages.values())
    final = para + "\n\n" + para + "\n\nDone."
    assert await w.finish(final) is True
    assert ch.messages == {"1": para, "2": para + "\n\nDone."}


async def test_finish_removes_extra_messages_when_final_is_shorter():
    ch, clock = EditChannel(), Clock()
    w = StreamWriter(ch, "c", clock=clock)
    para = ("word " * 300).strip()
    await w.update(para + "\n\n" + para)
    assert await w.finish("Short final.") is True
    assert ch.messages == {"1": "Short final."}


async def test_failed_edit_falls_back_and_deletes_partial():
    ch, clock = EditChannel(), Clock()
    w = StreamWriter(ch, "c", clock=clock)
    await w.update("y" * 60)
    ch.edit_ok = False
    clock.t = 5
    await w.update("y" * 80)
    assert w.broken
    assert await w.finish("done") is False
    assert ch.messages == {}


# --- router -----------------------------------------------------------------------------------


class StreamingAgent:
    def __init__(self, chunks, final, is_error=False):
        self.chunks, self.final, self.is_error = chunks, final, is_error
        self.kwargs: list[dict] = []

    async def run(self, key, prompt, **kw):
        self.kwargs.append(kw)
        on_text = kw.get("on_text")
        if on_text:
            for c in self.chunks:
                await on_text(c)
        return AgentReply(text=self.final, is_error=self.is_error)

    def needs_daily_reset(self, key, now):
        return False


def _router(agent, ch, stream=True):
    return Router(agent, {"fake": ch}, {"fake": {"u"}}, stream_replies=stream)


def _msg(text="hello"):
    return IncomingMessage(channel="fake", chat_id="c", user_id="u", text=text, message_id="m1")


async def test_router_streams_user_turn_and_ends_with_exact_text():
    ch = EditChannel()
    agent = StreamingAgent(["a" * 45, "a" * 45 + " b"], "The final reply.")
    await _router(agent, ch).handle(_msg())
    assert ch.ops[0][0] == "send" and ch.ops[0][3] == "m1"
    assert ch.typing_during_first_send is True
    assert ch.messages == {"1": "The final reply."}


async def test_router_error_reply_edits_partial_into_error():
    ch = EditChannel()
    agent = StreamingAgent(["a" * 45], "Sorry, something went wrong.", is_error=True)
    await _router(agent, ch).handle(_msg())
    assert ch.messages == {"1": "Sorry, something went wrong."}


async def test_router_flag_off_and_system_turns_do_not_stream():
    ch = EditChannel()
    agent = StreamingAgent(["a" * 45], "final")
    await _router(agent, ch, stream=False).handle(_msg())
    assert "on_text" not in agent.kwargs[-1]
    r = _router(agent, ch)
    await r.system_turn("fake", "c", "a task finished")
    assert "on_text" not in agent.kwargs[-1]
    assert [op[0] for op in ch.ops] == ["send", "send"]


async def test_router_without_edit_support_sends_normally():
    class NoEdit:
        name = "fake"

        def __init__(self):
            self.sent = []

        async def send(self, msg):
            self.sent.append(msg.text)
            return ["1"]

        @asynccontextmanager
        async def typing(self, chat_id):
            yield

    ch = NoEdit()
    agent = StreamingAgent(["a" * 45], "final")
    await _router(agent, ch).handle(_msg())
    assert "on_text" not in agent.kwargs[-1]
    assert ch.sent == ["final"]


# --- agent ------------------------------------------------------------------------------------


def _ev(event, parent=None):
    return StreamEvent(uuid="e", session_id="s", event=event, parent_tool_use_id=parent)


def _delta(text, parent=None):
    return _ev({"type": "content_block_delta", "delta": {"type": "text_delta", "text": text}}, parent)


class DeltaClient:
    seen_options = None

    def __init__(self, options=None):
        DeltaClient.seen_options = options

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def query(self, prompt):
        pass

    async def receive_response(self):
        yield _ev({"type": "message_start"})
        yield _delta("Let me ")
        yield _delta("check.")
        yield _ev({"type": "content_block_delta", "delta": {"type": "input_json_delta", "partial_json": "{"}})
        yield _delta("subagent text", parent="tool1")
        yield _ev({"type": "message_start"})
        yield _delta("Done")
        yield ResultMessage(
            subtype="success",
            duration_ms=1,
            duration_api_ms=1,
            is_error=False,
            num_turns=1,
            session_id="sid",
            total_cost_usd=0.0,
            usage={},
            result="Done!",
        )


async def test_agent_reports_text_deltas(tmp_path, monkeypatch):
    monkeypatch.setattr(agent_mod, "ClaudeSDKClient", DeltaClient)
    agent = MasterAgent(AgentConfig(workspace=tmp_path / "ws"), SessionStore(tmp_path / "s.db"))
    seen: list[str] = []

    async def on_text(t):
        seen.append(t)

    reply = await agent.run("discord:1", "hi", on_text=on_text)
    assert DeltaClient.seen_options.include_partial_messages is True
    assert seen == ["Let me ", "Let me check.", "Done"]
    assert reply.text == "Done!"

    await agent.run("discord:1", "hi")
    assert DeltaClient.seen_options.include_partial_messages is False
