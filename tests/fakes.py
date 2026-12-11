"""Shared test doubles (re-exported by conftest.py). One FakeChannel / FakeAgent superset: add behaviour
here instead of re-declaring a class per test file, so a new `Channel` method only needs one fake."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from datetime import datetime, timedelta

from personal_claude_assistant.core.agent import AgentReply
from personal_claude_assistant.core.interfaces import Card, OutgoingMessage


class Clock:
    """Injectable float clock (`clock=` params): `t` is the time, `advance(s)` / `mins(m)` move it."""

    def __init__(self, t: float = 1_000_000.0) -> None:
        self.t = t

    def __call__(self) -> float:
        return self.t

    def advance(self, seconds: float) -> None:
        self.t += seconds

    def mins(self, m: float) -> None:
        self.t += m * 60


class DtClock:
    """Injectable datetime clock (`now=` params); `t` is an alias of `now`."""

    def __init__(self, now: datetime) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now

    async def sleep(self, seconds: float) -> None:
        """Injectable `sleep=`: moves the clock instead of waiting."""
        self.now += timedelta(seconds=max(seconds, 1))
        await asyncio.sleep(0)

    @property
    def t(self) -> datetime:
        return self.now

    @t.setter
    def t(self, v: datetime) -> None:
        self.now = v


def sdk_result(result: str = "ok", **kw):
    """A successful SDK `ResultMessage` (override any field via `kw`)."""
    from claude_agent_sdk import ResultMessage

    fields = {
        "subtype": "success", "duration_ms": 1, "duration_api_ms": 1, "is_error": False, "num_turns": 1,
        "session_id": "sid", "total_cost_usd": 0.0, "usage": {}, "result": result,
    }  # fmt: skip
    return ResultMessage(**{**fields, **kw})


class FakeSDKClient:
    """Stand-in for `ClaudeSDKClient` (monkeypatch it into the module under test). Each subclass has its own
    `instances`; an instance records `options`, `queries` (all) and `prompt` (the last). `messages` is what
    `receive_response` yields (default: one success result); override the method for anything fancier."""

    instances: list = []
    messages: list = []

    def __init_subclass__(cls, **kw) -> None:
        super().__init_subclass__(**kw)
        cls.instances = []

    def __init__(self, options=None) -> None:
        self.options, self.queries, self.prompt = options, [], None
        type(self).instances.append(self)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def query(self, prompt, *a, **kw) -> None:
        self.prompt = prompt
        self.queries.append(prompt)

    async def receive_response(self):
        for m in self.messages or [sdk_result()]:
            yield m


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


class CardChannel:
    """Channel for card/report tests. `sent` rows are (text, card, {button: on_action}, files); ids are
    m1, m2, ...; `edits` records `edit_card` calls as (message_id, card)."""

    name = "fake"

    def __init__(self) -> None:
        self.sent: list[tuple[str, object, dict, list]] = []
        self.edits: list[tuple[str, object]] = []

    async def send(self, msg) -> list[str]:
        self.sent.append((msg.text, msg.card, {}, list(msg.files)))
        return [f"m{len(self.sent)}"]

    async def send_actions(
        self, chat_id, text, actions, on_action, reply_to=None, card=None, files=None, **kw
    ) -> list[str]:
        self.sent.append((text, card, {a: on_action for a in actions}, list(files or [])))
        return [f"m{len(self.sent)}"]

    async def edit_card(self, chat_id, message_id, card) -> bool:
        self.edits.append((message_id, card))
        return True

    @asynccontextmanager
    async def typing(self, chat_id):
        yield


class FakeAgent:
    """Echoes the prompt. `chunks` stream through `on_text` first (reply = last chunk); `gate` blocks the
    first run until set (`started` fires); `prompts`/`calls` record (key, prompt) / (prompt, kwargs)."""

    def __init__(self, reply: str | None = None, gate: asyncio.Event | None = None) -> None:
        self.prompts: list[tuple[str, str]] = []
        self.calls: list[tuple[str, dict]] = []
        self.chunks: list[str] = []
        self.reply: str | None = reply
        self.resets: list[str] = []
        self.summaries: list[str] = []
        self.summary_text: str | None = "- a fact"
        self.due = False
        self.model = "claude-haiku-5-5"
        self.gate = gate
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

    @property
    def texts(self) -> list[str]:
        """Just the prompts `run` got, without the session keys."""
        return [p for _, p in self.prompts]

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


class FakeNotify:
    """core/notify.Notify stand-in: records `send` calls as (text, actions, kwargs); `held=True` acts like the
    notice gate took the message (returns no message ids)."""

    def __init__(self, held: bool = False) -> None:
        self.sent: list[tuple[str, dict | None, dict]] = []
        self.held = held
        self.gate = None

    async def send(self, text: str, actions: dict | None = None, **kw) -> list[str]:
        self.sent.append((text, actions, kw))
        return [] if self.held else [str(len(self.sent))]
