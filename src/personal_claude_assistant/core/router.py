"""Routes incoming messages: allowlist → commands → master agent, one turn at a time per chat."""

from __future__ import annotations

import asyncio
import logging
from collections import defaultdict

from .agent import AgentRunner
from .interfaces import Channel, CommandHandler, IncomingMessage, OutgoingMessage

log = logging.getLogger(__name__)

HELP = "Commands:\n`/new` start a fresh conversation\n`/status` model, session, cost\n`/help` this list"


class Router:
    def __init__(
        self,
        agent: AgentRunner,
        channels: dict[str, Channel],
        allowed_users: dict[str, set[str]],
    ) -> None:
        self.agent = agent
        self.channels = channels
        self.allowed_users = allowed_users
        self._locks: defaultdict[str, asyncio.Lock] = defaultdict(asyncio.Lock)
        self.commands: dict[str, CommandHandler] = {
            "new": self._cmd_new,
            "reset": self._cmd_new,
            "status": self._cmd_status,
            "help": self._cmd_help,
        }

    def is_allowed(self, msg: IncomingMessage) -> bool:
        return msg.user_id in self.allowed_users.get(msg.channel, set())

    async def handle(self, msg: IncomingMessage) -> None:
        if not self.is_allowed(msg):
            log.info("ignored message from non-allowed user %s on %s", msg.user_id, msg.channel)
            return

        text = msg.text.strip()
        if text.startswith("/"):
            name, _, arg = text[1:].partition(" ")
            handler = self.commands.get(name.lower())
            if handler:
                await self._reply(msg, await handler(msg, arg.strip()))
                return

        if msg.attachments and not text:
            await self._reply(msg, "I can't read attachments yet, only text.")
            return
        if msg.attachments:
            names = ", ".join(a.filename for a in msg.attachments)
            text += f"\n\n(The user also attached files you can't see yet: {names})"
        if not text:
            return

        async with self._locks[msg.session_key]:
            channel = self.channels[msg.channel]
            async with channel.typing(msg.chat_id):
                reply = await self.agent.run(msg.session_key, text)
            await self._reply(msg, reply.text)

    async def _reply(self, msg: IncomingMessage, text: str) -> None:
        await self.channels[msg.channel].send(
            OutgoingMessage(chat_id=msg.chat_id, text=text, reply_to=msg.message_id)
        )

    async def _cmd_new(self, msg: IncomingMessage, arg: str) -> str:
        self.agent.reset(msg.session_key)
        return "Started a fresh conversation."

    async def _cmd_status(self, msg: IncomingMessage, arg: str) -> str:
        return self.agent.status(msg.session_key)

    async def _cmd_help(self, msg: IncomingMessage, arg: str) -> str:
        return HELP
