"""Discord channel adapter (discord.py)."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import discord

from ..config import DiscordConfig
from ..core.interfaces import Attachment, IncomingMessage, MessageHandler, OutgoingMessage
from .text import split_message

log = logging.getLogger(__name__)

MAX_LEN = 2000


class DiscordChannel:
    name = "discord"

    def __init__(self, token: str, cfg: DiscordConfig) -> None:
        self.token = token
        self.cfg = cfg
        intents = discord.Intents.default()
        intents.message_content = True
        self.client = discord.Client(intents=intents, allowed_mentions=discord.AllowedMentions.none())
        self._on_message: MessageHandler | None = None
        self.client.event(self.on_ready)
        self.client.event(self.on_message)

    # --- Channel protocol -------------------------------------------------------------------

    async def start(self, on_message: MessageHandler) -> None:
        self._on_message = on_message
        await self.client.start(self.token)

    async def stop(self) -> None:
        await self.client.close()

    async def send(self, msg: OutgoingMessage) -> None:
        channel = await self._get_channel(msg.chat_id)
        reference = None
        if msg.reply_to and not isinstance(channel, discord.DMChannel):
            reference = discord.MessageReference(
                message_id=int(msg.reply_to), channel_id=channel.id, fail_if_not_exists=False
            )
        for i, chunk in enumerate(split_message(msg.text, MAX_LEN)):
            await channel.send(chunk, reference=reference if i == 0 else None)

    @asynccontextmanager
    async def typing(self, chat_id: str) -> AsyncIterator[None]:
        channel = await self._get_channel(chat_id)
        async with channel.typing():
            yield

    async def create_thread(self, chat_id: str, title: str) -> str:
        channel = await self._get_channel(chat_id)
        if not isinstance(channel, discord.TextChannel):
            raise ValueError("Threads can only be created in server text channels, not DMs.")
        thread = await channel.create_thread(name=title[:100], type=discord.ChannelType.public_thread)
        return str(thread.id)

    # --- discord.py events ------------------------------------------------------------------

    async def on_ready(self) -> None:
        log.info("Discord connected as %s (id %s)", self.client.user, self.client.user.id)
        if not self.cfg.allowed_users:
            log.warning("channels.discord.allowed_users is empty: the bot will ignore everyone.")

    async def on_message(self, message: discord.Message) -> None:
        if message.author.bot or self._on_message is None:
            return
        if not self._should_handle(message):
            return

        is_thread = isinstance(message.channel, discord.Thread)
        incoming = IncomingMessage(
            channel=self.name,
            chat_id=str(message.channel.id),
            user_id=str(message.author.id),
            text=self._strip_mention(message.content),
            message_id=str(message.id),
            thread_id=str(message.channel.id) if is_thread else None,
            is_dm=isinstance(message.channel, discord.DMChannel),
            author_name=message.author.display_name,
            attachments=[Attachment(a.filename, a.url, a.content_type, a.size) for a in message.attachments],
        )
        try:
            await self._on_message(incoming)
        except Exception:
            log.exception("error while handling Discord message %s", message.id)

    # --- helpers ----------------------------------------------------------------------------

    def _should_handle(self, message: discord.Message) -> bool:
        channel = message.channel
        if isinstance(channel, discord.DMChannel):
            return True
        main = self.cfg.main_channel
        if main is not None:
            if channel.id == main:
                return True
            if isinstance(channel, discord.Thread) and channel.parent_id == main:
                return True
        return self.client.user is not None and self.client.user in message.mentions

    def _strip_mention(self, content: str) -> str:
        if self.client.user is None:
            return content
        uid = self.client.user.id
        return content.replace(f"<@{uid}>", "").replace(f"<@!{uid}>", "").strip()

    async def _get_channel(self, chat_id: str):
        cid = int(chat_id)
        return self.client.get_channel(cid) or await self.client.fetch_channel(cid)
