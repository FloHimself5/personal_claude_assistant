"""Discord channel adapter (discord.py)."""

from __future__ import annotations

import asyncio
import contextlib
import contextvars
import io
import logging
from collections.abc import AsyncIterator, Awaitable, Callable, Iterable
from contextlib import asynccontextmanager
from dataclasses import replace
from pathlib import Path
from typing import Any

import aiohttp
import discord

from ..config import DiscordConfig
from ..core.actions import DURABLE_ID_PREFIX, message_for
from ..core.actions import registry as action_registry
from ..core.interfaces import (
    SAY_PREFIX,
    Attachment,
    Card,
    CardButton,
    ChannelRefused,
    IncomingMessage,
    MessageHandler,
    Notice,
    OutgoingMessage,
)
from .discord_cards import build_view, card_buttons, disable_buttons, quiet_text
from .discord_commands import SuggestFn, build_commands
from .text import split_message

log = logging.getLogger(__name__)

MAX_LEN = 2000
MAX_FILES = 10
CARD_CLICKS_MAX = 200
"""Card messages with decision rows whose click handler is kept for row edits."""
RETRY_MIN = 5.0
RETRY_MAX = 300.0
"""Backoff bounds (seconds) for login/gateway retries after network failures."""


_SILENT: contextvars.ContextVar[bool] = contextvars.ContextVar("discord_silent", default=False)
"""Set while posting a silent copy (see `Notice.silent`)."""


def _refusal(e: BaseException) -> str:
    """What to check when Discord turns the bot away for good; "" for any other error."""
    if isinstance(e, discord.LoginFailure) or (isinstance(e, discord.ConnectionClosed) and e.code == 4004):
        return "Discord refuses the bot token (check DISCORD_TOKEN, then restart)"
    if isinstance(e, discord.PrivilegedIntentsRequired):
        return "the bot needs the Message Content intent (Discord developer portal > Bot, then restart)"
    return ""


class DiscordChannel:
    name = "discord"
    message_limit = MAX_LEN

    def __init__(self, token: str, cfg: DiscordConfig) -> None:
        self.token = token
        self.cfg = cfg
        intents = discord.Intents.default()
        intents.message_content = True
        self.client = discord.Client(intents=intents, allowed_mentions=discord.AllowedMentions.none())
        self._on_message: MessageHandler | None = None
        self.refused: str = ""
        """Why Discord turned the bot away for good (see `ChannelRefused`); "" while it did not."""
        self._refused = asyncio.Event()
        self.tree = discord.app_commands.CommandTree(self.client)
        self._slash_names: set[str] | None = None
        self._slash_synced = False
        self._slash_task: asyncio.Task | None = None
        self._interactions: dict[str, tuple[discord.Interaction, bool]] = {}
        self._answered: set[str] = set()
        self._card_clicks: dict[str, tuple[Any, list[CardButton], float, dict[str, str]]] = {}
        self._live_ids: set[str] = set()
        """custom_ids of durable buttons whose view (in-memory callback) is still alive."""
        self.client.event(self.on_ready)
        self.client.event(self.on_interaction)
        self.client.event(self.on_message)

    # --- Channel protocol -------------------------------------------------------------------

    async def start(self, on_message: MessageHandler) -> None:
        self._on_message = on_message
        try:
            async with self.client:
                await self._retry("login", lambda: self.client.login(self.token))
                while not self.client.is_closed():
                    await self._retry("connect", lambda: self.client.connect(reconnect=True))
        except discord.DiscordException as e:
            if not (why := _refusal(e)):
                raise
            self.refused = why
            self._refused.set()  # whoever waits for the connection would wait forever
            raise ChannelRefused(why) from e

    async def _retry(self, what: str, call: Callable[[], Awaitable[None]]) -> None:
        """Run `call`, retrying network failures with backoff (5 s doubling up to 300 s).

        discord.py's own reconnect loop crashes with `AttributeError` on `self.ws.sequence` when
        the gateway never opened (e.g. DNS down after wake); that and plain network errors are
        retried here instead of taking the whole app down. A refused token ends the channel."""
        delay = RETRY_MIN
        while not self.client.is_closed():
            try:
                await call()
                return
            except (OSError, aiohttp.ClientError, discord.GatewayNotFound) as e:
                err: BaseException = e
            except AttributeError as e:
                if getattr(self.client, "ws", None) is not None:
                    raise
                err = e
            log.warning("discord %s failed (%s: %s); retrying in %.0fs", what, type(err).__name__, err, delay)
            await asyncio.sleep(delay)
            delay = min(delay * 2, RETRY_MAX)

    async def stop(self) -> None:
        await self.client.close()

    @staticmethod
    def _quiet() -> dict[str, bool]:
        """`silent=True` (no ping) for the copy of a notification the app already delivered."""
        return {"silent": True} if _SILENT.get() else {}

    async def send(self, msg: OutgoingMessage) -> list[str]:
        token = _SILENT.set(bool(msg.notice and msg.notice.silent))
        try:
            return await self._send_all(msg)
        finally:
            _SILENT.reset(token)

    async def _send_all(self, msg: OutgoingMessage) -> list[str]:
        if msg.files and msg.card is None and msg.text.strip() and msg.reply_to not in self._interactions:
            return await self._send_text_with_files(msg)
        ids = await self._send(msg)
        return ids + await self._send_files(msg.chat_id, msg.files)

    async def _send_text_with_files(self, msg: OutgoingMessage) -> list[str]:
        """Plain text with the files uploaded on its last chunk (falls back to text only)."""
        channel = await self._get_channel(msg.chat_id)
        paths = [Path(f) for f in msg.files][:MAX_FILES]
        chunks = split_message(msg.text, MAX_LEN)
        ids = [str((await channel.send(c, **self._quiet())).id) for c in chunks[:-1]]
        try:
            files = [discord.File(str(p), filename=p.name) for p in paths]
            sent = await channel.send(chunks[-1], files=files, **self._quiet())
        except (OSError, discord.HTTPException):
            log.exception("could not upload %d file(s)", len(paths))
            sent = await channel.send(chunks[-1], **self._quiet())
        return [*ids, str(sent.id)]

    async def _send_files(self, chat_id: str, files: Iterable[Path] | None) -> list[str]:
        """Upload `files` in one message right after a post (also after Components V2 cards, which
        are edited later and would lose inline file components)."""
        paths = [Path(f) for f in files or []][:MAX_FILES]
        if not paths:
            return []
        channel = await self._get_channel(chat_id)
        try:
            sent = await channel.send(
                files=[discord.File(str(p), filename=p.name) for p in paths], **self._quiet()
            )
        except (OSError, discord.HTTPException):
            log.exception("could not upload %d file(s)", len(paths))
            return []
        return [str(sent.id)]

    async def _send(self, msg: OutgoingMessage) -> list[str]:
        if msg.card is not None and msg.card.kind == "quiet":
            msg = replace(msg, text=quiet_text(msg.card), card=None)
        if msg.card is not None and msg.card.kind == "route":  # no map here: the text has the link
            msg = replace(msg, card=None)
        if msg.card is not None:
            ids = await self._send_card(msg.chat_id, msg.card, [], None, msg.reply_to)
            if ids is not None:
                return ids
        if msg.reply_to and msg.reply_to in self._interactions:
            return await self._send_followup(msg.reply_to, msg.text)
        channel = await self._get_channel(msg.chat_id)
        reference = None
        if msg.reply_to and not isinstance(channel, discord.DMChannel):
            reference = discord.MessageReference(
                message_id=int(msg.reply_to), channel_id=channel.id, fail_if_not_exists=False
            )
        ids: list[str] = []
        for i, chunk in enumerate(split_message(msg.text, MAX_LEN)):
            sent = await channel.send(chunk, reference=reference if i == 0 else None, **self._quiet())
            ids.append(str(sent.id))
        return ids

    @asynccontextmanager
    async def typing(self, chat_id: str) -> AsyncIterator[None]:
        channel = await self._get_channel(chat_id)
        async with channel.typing():
            yield

    async def ask_buttons(
        self,
        chat_id: str,
        text: str,
        options: list[str],
        on_choice: Callable[[str], Awaitable[None]],
        timeout: float = 600,
    ) -> None:
        channel = await self._get_channel(chat_id)
        allowed = {int(u) for u in self.cfg.allowed_users}
        view = discord.ui.View(timeout=timeout)
        state: dict[str, discord.Message | None] = {"msg": None}
        done = False

        def disable() -> None:
            for item in view.children:
                item.disabled = True  # type: ignore[union-attr]

        def make_cb(label: str):
            async def cb(interaction: discord.Interaction) -> None:
                nonlocal done
                if interaction.user.id not in allowed:
                    await interaction.response.send_message("Not for you.", ephemeral=True)
                    return
                if done:
                    await interaction.response.defer()
                    return
                done = True
                disable()
                view.stop()
                await interaction.response.edit_message(content=f"{text}\n→ {label}", view=view)
                try:
                    await on_choice(label)
                except Exception:
                    log.exception("button callback failed")

            return cb

        for label in options:
            button: discord.ui.Button = discord.ui.Button(label=label[:80])
            button.callback = make_cb(label)  # type: ignore[method-assign]
            view.add_item(button)

        async def on_timeout() -> None:
            if done:
                return
            disable()
            msg = state["msg"]
            if msg is not None:
                with contextlib.suppress(discord.HTTPException):
                    await msg.edit(view=view)

        view.on_timeout = on_timeout  # type: ignore[method-assign]
        state["msg"] = await channel.send(text[:MAX_LEN], view=view)

    async def edit(self, chat_id: str, message_id: str, text: str) -> bool:
        return await self.edit_message(chat_id, message_id, text)

    async def send_actions(
        self,
        chat_id: str,
        text: str,
        actions: list[str],
        on_action: Callable[[str], Awaitable[None]],
        timeout: float = 86400,
        once: bool = False,
        reply_to: str | None = None,
        card: Card | None = None,
        files: list[Path] | None = None,
        importance: str | None = None,  # notification hint for other channels; Discord has none
        notice: Notice | None = None,
        durable: dict[str, str] | None = None,
    ) -> list[str]:
        token = _SILENT.set(bool(notice and notice.silent))
        try:
            ids = await self._send_actions(
                chat_id, text, actions, on_action, timeout, once, reply_to, card, _custom_ids(durable)
            )
            return ids + await self._send_files(chat_id, files)
        finally:
            _SILENT.reset(token)

    async def _send_actions(
        self,
        chat_id: str,
        text: str,
        actions: list[str],
        on_action: Callable[[str], Awaitable[None]],
        timeout: float,
        once: bool,
        reply_to: str | None,
        card: Card | None,
        custom_ids: dict[str, str] | None = None,
    ) -> list[str]:
        custom_ids = custom_ids or {}
        if card is not None and card.kind == "quiet":
            text, card = quiet_text(card), None
        if card is not None and card.kind == "route":
            card = None
        if card is not None and not once:
            ids = await self._send_card(chat_id, card, actions, on_action, reply_to, timeout, custom_ids)
            if ids is not None:
                return ids
        channel = await self._get_channel(chat_id)
        allowed = {int(u) for u in self.cfg.allowed_users}
        view = discord.ui.View(timeout=timeout)
        state: dict[str, discord.Message | None] = {"msg": None}
        chunks = split_message(text, MAX_LEN)
        last = chunks[-1] if chunks else ""
        done = False

        def disable() -> None:
            for item in view.children:
                item.disabled = True  # type: ignore[union-attr]

        def make_cb(label: str):
            async def cb(interaction: discord.Interaction) -> None:
                nonlocal done
                if interaction.user.id not in allowed:
                    await interaction.response.send_message("Not for you.", ephemeral=True)
                    return
                if once:
                    if done:
                        await interaction.response.defer()
                        return
                    done = True
                    disable()
                    view.stop()
                    await interaction.response.edit_message(content=f"{last}\n→ {label}"[:MAX_LEN], view=view)
                else:
                    await interaction.response.defer()
                try:
                    await on_action(label)
                except Exception:
                    log.exception("action callback failed")

            return cb

        for label in actions:
            extra = {"custom_id": custom_ids[label]} if label in custom_ids else {}
            button: discord.ui.Button = discord.ui.Button(label=label[:80], **extra)
            button.callback = make_cb(label)  # type: ignore[method-assign]
            view.add_item(button)
        live = {custom_ids[a] for a in actions if a in custom_ids}
        self._live_ids |= live

        async def on_timeout() -> None:
            self._live_ids.difference_update(live)
            disable()
            msg = state["msg"]
            if msg is not None and not done:
                with contextlib.suppress(discord.HTTPException):
                    await msg.edit(view=view)

        view.on_timeout = on_timeout  # type: ignore[method-assign]
        reference = None
        if reply_to and not isinstance(channel, discord.DMChannel):
            reference = discord.MessageReference(
                message_id=int(reply_to), channel_id=channel.id, fail_if_not_exists=False
            )
        ids: list[str] = []
        for i, chunk in enumerate(chunks):
            final = i == len(chunks) - 1
            sent = await channel.send(
                chunk,
                reference=reference if i == 0 else None,
                **({"view": view} if final else {}),
                **self._quiet(),
            )
            ids.append(str(sent.id))
            if final:
                state["msg"] = sent
        return ids

    async def _send_card(
        self,
        chat_id: str,
        card: Card,
        actions: list[str],
        on_action: Callable[[str], Awaitable[None]] | None,
        reply_to: str | None,
        timeout: float = 86400,
        custom_ids: dict[str, str] | None = None,
    ) -> list[str] | None:
        """Post `card` as a Components V2 message; None when it does not fit (caller sends the text).
        Say-buttons go through the slash-command path; the others call `on_action(key)`."""
        allowed = {int(u) for u in self.cfg.allowed_users}

        async def on_click(button: CardButton, interaction: discord.Interaction) -> None:
            if button.key.startswith(SAY_PREFIX):
                await self._run_slash(interaction, button.key[len(SAY_PREFIX) :], False)
                return
            if interaction.user.id not in allowed:
                await interaction.response.send_message("Not for you.", ephemeral=True)
                return
            await interaction.response.defer()
            if on_action is None:
                return
            try:
                await on_action(button.key)
            except Exception:
                log.exception("card action failed")

        buttons = card_buttons(card, actions)
        custom_ids = custom_ids or {}
        view = build_view(card, buttons, on_click, timeout, custom_ids)
        if view is None:
            log.info("card too large for one message; sending text")
            return None
        if reply_to and reply_to in self._interactions:
            interaction, ephemeral = self._interactions[reply_to]
            self._answered.add(reply_to)
            sent = await interaction.followup.send(view=view, ephemeral=ephemeral, wait=True)
        else:
            channel = await self._get_channel(chat_id)
            reference = None
            if reply_to and not isinstance(channel, discord.DMChannel):
                reference = discord.MessageReference(
                    message_id=int(reply_to), channel_id=channel.id, fail_if_not_exists=False
                )
            sent = await channel.send(view=view, reference=reference, **self._quiet())
        live = set(custom_ids.values())
        self._live_ids |= live

        async def on_timeout() -> None:
            self._live_ids.difference_update(live)
            disable_buttons(view)
            with contextlib.suppress(discord.HTTPException):
                await sent.edit(view=view)

        view.on_timeout = on_timeout  # type: ignore[method-assign]
        if card.rows:  # decision rows: an edit may keep the other rows clickable
            self._card_clicks[str(sent.id)] = (on_click, buttons, timeout, custom_ids)
            while len(self._card_clicks) > CARD_CLICKS_MAX:
                self._card_clicks.pop(next(iter(self._card_clicks)))
        return [str(sent.id)]

    # --- board helpers (Discord-specific, deliberately not part of the generic Channel protocol) ---

    async def wait_ready(self) -> None:
        """Until connected; at once when Discord refused the bot (a post then raises `ChannelRefused`)."""
        with contextlib.suppress(ChannelRefused):
            await self._connected()

    async def _connected(self) -> None:
        if not self.refused:
            waits = [asyncio.ensure_future(w()) for w in (self.client.wait_until_ready, self._refused.wait)]
            try:
                await asyncio.wait(waits, return_when=asyncio.FIRST_COMPLETED)
            finally:
                for w in waits:
                    w.cancel()
        if self.refused:
            raise ChannelRefused(self.refused)
        waits[0].result()

    async def find_text_channel(self, chat_id: str, name: str) -> str | None:
        """ID of the text channel `name` in the same server as `chat_id`, or None."""
        await self._connected()
        guild = getattr(await self._get_channel(chat_id), "guild", None)
        if guild is None:
            return None
        for ch in guild.text_channels:
            if ch.name == name:
                return str(ch.id)
        return None

    async def edit_message(self, chat_id: str, message_id: str, text: str) -> bool:
        """Edit a bot message; False if it no longer exists."""
        await self._connected()
        channel = await self._get_channel(chat_id)
        try:
            await channel.get_partial_message(int(message_id)).edit(content=text[:MAX_LEN])
        except discord.NotFound:
            return False
        except aiohttp.ClientConnectionError as e:  # e.g. ServerDisconnectedError: callers see OSError
            raise OSError(f"discord unreachable: {e}") from e
        return True

    async def edit_card(self, chat_id: str, message_id: str, card: Card, keep_open: bool = False) -> bool:
        """Replace a card message with `card` (its buttons shown disabled; with `keep_open` the open
        decision rows stay clickable); False if gone or too large."""
        handler = self._card_clicks.get(message_id) if keep_open else None
        if handler is not None:
            on_click, buttons, timeout, custom_ids = handler
            view = build_view(card, buttons, on_click, timeout, custom_ids)
        else:
            self._card_clicks.pop(message_id, None)
            view = build_view(card, list(card.buttons), None, timeout=None)
            if view is not None:
                disable_buttons(view)
        if view is None:
            return False
        await self._connected()
        channel = await self._get_channel(chat_id)
        try:
            await channel.get_partial_message(int(message_id)).edit(view=view)
        except discord.NotFound:
            return False
        return True

    async def send_file(self, chat_id: str, data: bytes | str | Path, filename: str, text: str = "") -> str:
        """Upload a file (bytes or a path); returns the new message id."""
        await self._connected()
        channel = await self._get_channel(chat_id)
        raw = Path(data).read_bytes() if isinstance(data, str | Path) else data
        sent = await channel.send(text[:MAX_LEN] or None, file=discord.File(io.BytesIO(raw), filename))
        return str(sent.id)

    async def delete_message(self, chat_id: str, message_id: str) -> None:
        await self._connected()
        channel = await self._get_channel(chat_id)
        with contextlib.suppress(discord.NotFound):
            await channel.get_partial_message(int(message_id)).delete()

    # --- discord.py events ------------------------------------------------------------------

    async def on_interaction(self, interaction: discord.Interaction) -> None:
        """A durable button whose view is gone (posted before a restart): resolve the stored action."""
        if interaction.type != discord.InteractionType.component:
            return
        custom_id = str((interaction.data or {}).get("custom_id") or "")
        if not custom_id.startswith(DURABLE_ID_PREFIX) or custom_id in self._live_ids:
            return  # not durable, or the live view's own callback handles it
        await self.resolve_stored(interaction, custom_id[len(DURABLE_ID_PREFIX) :])

    async def resolve_stored(self, interaction: Any, action_id: str) -> str:
        """Run a stored action for an allowed user; used/expired clicks get a short ephemeral line."""
        if interaction.user.id not in {int(u) for u in self.cfg.allowed_users}:
            await interaction.response.send_message("Not for you.", ephemeral=True)
            return "denied"
        reg = action_registry()
        state = reg.state(action_id)
        if state != "ok":
            await interaction.response.send_message(message_for(state), ephemeral=True)
            return state
        await interaction.response.defer()
        try:
            state = await reg.run(action_id)
        except Exception:
            log.exception("stored action failed")
            return "error"
        if state != "ok":
            with contextlib.suppress(discord.HTTPException):
                await interaction.followup.send(message_for(state), ephemeral=True)
        return state

    async def on_ready(self) -> None:
        log.info("Discord connected as %s (id %s)", self.client.user, self.client.user.id)
        if not self.cfg.allowed_users:
            log.warning("channels.discord.allowed_users is empty: the bot will ignore everyone.")
        if self._slash_names is not None and not self._slash_synced:
            await self._sync_slash_commands()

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
            attachments=[
                Attachment(a.filename, a.url, a.content_type, a.size, getattr(a, "duration", None))
                for a in message.attachments
            ],
            reply_to_id=str(message.reference.message_id)
            if message.reference and message.reference.message_id
            else None,
        )
        try:
            await self._on_message(incoming)
        except Exception:
            log.exception("error while handling Discord message %s", message.id)

    # --- slash commands -----------------------------------------------------------------------

    def setup_slash_commands(
        self, enabled: Iterable[str], suggest: dict[str, SuggestFn] | None = None
    ) -> None:
        """Register slash commands for the enabled router commands; synced to the main channels' servers on
        ready (or right away if already connected). No-op when `discord.slash_commands` is off."""
        if not self.cfg.slash_commands:
            return
        self._slash_names = set(enabled)
        self.tree.clear_commands(guild=None)
        for cmd in build_commands(self._slash_names, self._run_slash, suggest, self._is_allowed):
            self.tree.add_command(cmd)
        if self.client.is_ready():
            self._slash_task = asyncio.create_task(self._sync_slash_commands())

    async def _sync_slash_commands(self) -> None:
        self._slash_synced = True
        guilds = {
            g.id: g
            for cid in self.cfg.main_channels
            if (g := getattr(self.client.get_channel(cid), "guild", None))
        }
        try:
            if not guilds:
                await self.tree.sync()
                log.info("slash commands synced globally (no main channel server; may take up to an hour)")
                return
            for guild in guilds.values():
                self.tree.copy_global_to(guild=guild)
                await self.tree.sync(guild=guild)
            # drop stale global copies so commands don't show twice
            self.tree.clear_commands(guild=None)
            await self.tree.sync()
            log.info("slash commands synced to %d server(s)", len(guilds))
        except discord.HTTPException:
            self._slash_synced = False
            log.exception("slash command sync failed")

    def _is_allowed(self, user_id: int) -> bool:
        return user_id in set(self.cfg.allowed_users)

    async def _run_slash(self, interaction: discord.Interaction, text: str, ephemeral: bool) -> None:
        """Feed a slash command's text through the normal message path; replies go via the interaction."""
        if not self._is_allowed(interaction.user.id):
            await interaction.response.send_message("Not for you.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=ephemeral, thinking=True)
        token = f"slash:{interaction.id}"
        self._interactions[token] = (interaction, ephemeral)
        channel = interaction.channel
        incoming = IncomingMessage(
            channel=self.name,
            chat_id=str(interaction.channel_id),
            user_id=str(interaction.user.id),
            text=text,
            message_id=token,
            thread_id=str(interaction.channel_id) if isinstance(channel, discord.Thread) else None,
            is_dm=isinstance(channel, discord.DMChannel),
            author_name=getattr(interaction.user, "display_name", "") or "",
        )
        try:
            if self._on_message is not None:
                await self._on_message(incoming)
        except Exception:
            # only the command word: the arguments are the user's words (a note, a message to someone)
            log.exception("error while handling slash command %s", (text.split() or [""])[0])
            await self._send_followup(token, "Something went wrong.")
        finally:
            if token not in self._answered:
                with contextlib.suppress(discord.HTTPException):
                    await interaction.followup.send("Done.", ephemeral=ephemeral)
            self._interactions.pop(token, None)
            self._answered.discard(token)

    async def _send_followup(self, token: str, text: str) -> list[str]:
        interaction, ephemeral = self._interactions[token]
        self._answered.add(token)
        ids: list[str] = []
        for chunk in split_message(text, MAX_LEN):
            sent = await interaction.followup.send(chunk, ephemeral=ephemeral, wait=True)
            ids.append(str(sent.id))
        return ids

    # --- helpers ----------------------------------------------------------------------------

    def _should_handle(self, message: discord.Message) -> bool:
        channel = message.channel
        if isinstance(channel, discord.DMChannel):
            return True
        mains = self.cfg.main_channels
        if channel.id in mains:
            return True
        if isinstance(channel, discord.Thread) and channel.parent_id in mains:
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


def _custom_ids(durable: dict[str, str] | None) -> dict[str, str]:
    """{key: Discord custom_id} of the durable buttons."""
    return {k: DURABLE_ID_PREFIX + v for k, v in (durable or {}).items()}
