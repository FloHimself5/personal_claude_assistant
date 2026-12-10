"""Shared test doubles (re-exported by conftest.py). One FakeChannel / FakeAgent superset: add behaviour
here instead of re-declaring a class per test file, so a new `Channel` method only needs one fake."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager

from personal_claude_assistant.core.agent import AgentReply
from personal_claude_assistant.core.interfaces import Card, OutgoingMessage


class FakeChannel:
    """Records `send` (OutgoingMessage list in `sent`) and `send_actions` (`actions`, `on_action`)."""

    def __init__(self, name: str = "fake") -> None:
        self.name = name
        self.sent: list[OutgoingMessage] = []
        self.actions: list[tuple[str, list[str], Card | None, str | None]] = []
        self.on_action = None

    async def send(self, msg: OutgoingMessage) -> list[str]:
        self.sent.append(msg)
        return ["1"]

    async def send_actions(
        self, chat_id, text, actions, on_action, timeout=86400, once=False, reply_to=None, card=None
    ):
        self.actions.append((text, actions, card, reply_to))
        self.on_action = on_action
        return ["2"]

    @asynccontextmanager
    async def typing(self, chat_id):
        yield


class FakeAgent:
    """Echoes the prompt. `chunks` stream through `on_text` first (reply = last chunk); `gate` blocks the
    first run until set (`started` fires); `prompts`/`calls` record (key, prompt) / (prompt, kwargs)."""

    def __init__(self) -> None:
        self.prompts: list[tuple[str, str]] = []
        self.calls: list[tuple[str, dict]] = []
        self.chunks: list[str] = []
        self.reply: str | None = None
        self.resets: list[str] = []
        self.summaries: list[str] = []
        self.summary_text: str | None = "- a fact"
        self.due = False
        self.model = "claude-haiku-5-5"
        self.gate: asyncio.Event | None = None
        self.started = asyncio.Event()

    async def run(self, key, prompt, on_text=None, **kw):
        self.prompts.append((key, prompt))
        self.calls.append((prompt, kw))
        if self.gate is not None and len(self.prompts) == 1:
            self.started.set()
            await self.gate.wait()
        for c in self.chunks:
            if on_text:
                await on_text(c)
        if self.chunks:
            return AgentReply(text=self.chunks[-1])
        return AgentReply(text=self.reply if self.reply is not None else f"echo: {prompt}")

    async def oneshot(self, prompt, *, source, ref, model=None, **kw):
        return "phrased"

    def reset(self, key):
        self.resets.append(key)

    def status(self, key):
        return "status ok"

    async def summarize_and_reset(self, key):
        self.summaries.append(key)
        self.due = False
        return self.summary_text

    def needs_daily_reset(self, key, now):
        return self.due

    def current_model(self, key):
        return self.model

    def model_aliases(self):
        return {"haiku": "claude-haiku-5-5", "sonnet": "claude-sonnet-5-5"}

    def set_model(self, key, alias):
        if alias not in ("haiku", "sonnet"):
            raise ValueError("Unknown model 'x'. Available: haiku, sonnet, default")
        self.model = self.model_aliases()[alias]
        return self.model
