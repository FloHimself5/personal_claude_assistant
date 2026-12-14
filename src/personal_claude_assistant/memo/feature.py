"""The memo feature: a long voice message (or one starting with "memo"/"Notiz", or `/memo <text>`) is split
into todos, shopping items, appointments, reminders and notes and confirmed on one card."""

import logging
from typing import Any

from ..config import MemoConfig
from ..core.feature import Feature, FeatureContext, Intercept
from ..core.interfaces import CommandHandler, IncomingMessage
from .service import MemoService
from .split import is_memo, strip_prefix

log = logging.getLogger("assistant")

NOTHING = "I couldn't find anything to file in that memo."


class MemoFeature(Feature):
    name = "memo"
    config_model = MemoConfig
    config_section = "memo"
    after = ("kitchen", "todos", "calendar")

    def __init__(self) -> None:
        self.svc: MemoService | None = None
        self.cfg = MemoConfig()
        self.ctx: FeatureContext | None = None

    def build(self, ctx: FeatureContext, cfg: MemoConfig) -> Any:
        todos = ctx.get("todos")
        if todos is None:
            return None
        self.ctx, self.cfg = ctx, cfg
        self.svc = MemoService(
            self._ask,
            ctx.channels,
            todos,
            ctx.settings.agent.workspace,
            ctx.get("kitchen"),
            ctx.get("calendar"),
            cfg.max_items,
        )
        return self.svc

    async def _ask(self, prompt: str) -> str | None:
        agent = self.ctx.agent if self.ctx else None
        if agent is None or not hasattr(agent, "oneshot"):
            return None
        model = self.ctx.settings.agent.models.get(self.cfg.model) if self.cfg.model else None
        # splitting a transcript into items needs no persona, memory or notes
        return await agent.oneshot(prompt, source="memo", ref="split", model=model, minimal=True)

    async def handle(self, msg: IncomingMessage, text: str) -> bool:
        """Split `text` and post the card; False when the memo path did not apply (the message goes on)."""
        ch = self.ctx.channels.get(msg.channel) if self.ctx else None
        if self.svc is None or ch is None:
            return False
        try:
            return await self.svc.propose(ch, msg.chat_id, text)
        except Exception:
            log.exception("memo: the split failed")
            return False

    def intercepts(self) -> list[Intercept]:
        async def memo(msg: IncomingMessage) -> str | None:
            if not is_memo(msg.text, msg.voice, msg.voice_seconds, self.cfg.min_seconds):
                return None
            return "" if await self.handle(msg, strip_prefix(msg.text)) else None

        return [memo]

    def commands(self) -> dict[str, CommandHandler]:
        async def cmd(msg: IncomingMessage, arg: str) -> str:
            text = strip_prefix(arg) if arg.strip() else ""
            if not text:
                return "Send a voice message, or `/memo <what is on your mind>`; I'll sort it into tasks."
            return "" if await self.handle(msg, text) else NOTHING

        return {"memo": cmd}
