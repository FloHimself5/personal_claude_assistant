"""Channel-agnostic core types. Channels and plugins only depend on this module."""

from __future__ import annotations

import inspect
from collections.abc import Awaitable, Callable
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, Protocol, runtime_checkable

if TYPE_CHECKING:
    from ..config import Settings


@dataclass
class Attachment:
    filename: str
    url: str
    content_type: str | None = None
    size: int = 0
    duration: float | None = None
    """Seconds, for voice messages (if the channel reports it)."""
    path: str | None = None
    """Local copy once downloaded (set by the media processor)."""
    lang: str | None = None
    """Spoken-language hint for voice (two lowercase letters, e.g. "de"); None = auto-detect."""


@dataclass
class IncomingMessage:
    channel: str
    """Name of the channel adapter, e.g. "discord"."""
    chat_id: str
    """Where to reply. For a message in a thread this is the thread's ID."""
    user_id: str
    text: str
    message_id: str | None = None
    thread_id: str | None = None
    """Set when the message was written inside a thread."""
    is_dm: bool = False
    author_name: str = ""
    attachments: list[Attachment] = field(default_factory=list)
    reply_to_id: str | None = None
    """ID of the message this one replies to (if the channel supports replies)."""
    session: str | None = None
    """Explicit conversation key (e.g. to share one session across channels); default channel + chat."""
    voice: bool = False
    """The text came from a transcribed voice memo (set by the router)."""
    voice_seconds: float = 0.0
    """Length of the transcribed audio when the channel reported it (0 = unknown; set by the router)."""
    written: datetime | None = None
    """Local time it was typed, when it arrives late (it waited on an offline phone); None = just now."""

    @property
    def session_key(self) -> str:
        """One conversation per channel + chat, unless the channel set `session`."""
        return self.session or f"{self.channel}:{self.chat_id}"


CardAccent = Literal["default", "attention", "ok", "error"]
Importance = Literal["alert", "job", "normal", "low"]
"""low = shown in the chat but never notifies (e.g. quiet task lines)."""
SAY_PREFIX = "say:"
"""Card button action prefix: clicking feeds the rest to the chat as the clicking user's own message."""


@dataclass
class CardSection:
    heading: str
    lines: list[str] = field(default_factory=list)
    collapsed: bool = False
    """Shown as just the header until opened (the app) / as one compact line (Discord)."""
    key: str = ""
    """Stable section id (briefing prefs and open tracking)."""
    why: str = ""
    """"Why this?": where the section's facts come from (shown in the expanded view)."""


@dataclass
class CardButton:
    label: str
    action: str = ""
    """Key of a callback in the actions sent along (default: the label), or ``"say:<text>"``."""
    url: str = ""
    """Link button: opens this URL (no callback); channels without link buttons drop it."""

    @property
    def key(self) -> str:
        return self.action or self.label


@dataclass
class CardStat:
    """A number tile (e.g. ``3`` / ``moved``)."""

    label: str
    value: str


@dataclass
class CardRow:
    """A decision row: text, a small meta line and its own buttons; `done` = the answer (row greyed)."""

    text: str
    meta: str = ""
    buttons: list[CardButton] = field(default_factory=list)
    done: str = ""
    group: str = ""
    """Small heading the row is listed under (``list`` cards: day or area); consecutive rows share one."""
    action: str = ""
    """Single "Done" action of a compact list row, ``<kind>.done:<id>`` (e.g. ``todo.done:12``); the app runs
    it through its own offline outbox, other channels ignore it."""


CardKind = Literal["", "quiet", "report", "route", "action", "list"]
LIST_COLLAPSED_AFTER = 5
"""A ``list`` card shows this many rows, the rest behind "show all"."""


@dataclass
class Card:
    """Optional structured layout of a message. Channels that can render it do; others use the text.

    Report extensions (all optional): `kind` ``quiet`` = one muted line (tap opens `url`), ``report`` =
    task report card, ``route`` = car route map (`data` holds the route), ``action`` = device
    actions for the phone (`data["actions"]`, see core/device_actions.py); `header` small mono line,
    `chip` status chip, `stats` tiles, `rows` decisions."""

    title: str
    subtitle: str = ""
    accent: CardAccent = "default"
    sections: list[CardSection] = field(default_factory=list)
    buttons: list[CardButton] = field(default_factory=list)
    footer: str = ""
    kind: CardKind = ""
    header: str = ""
    chip: str = ""
    stats: list[CardStat] = field(default_factory=list)
    rows: list[CardRow] = field(default_factory=list)
    url: str = ""
    """Link the whole card opens (quiet lines: the full report)."""
    data: dict[str, Any] = field(default_factory=dict)
    """Kind-specific structured payload (e.g. the route geometry); channels without a renderer ignore it."""
    collapsed_after: int = 0
    """``list`` cards: rows beyond this many are hidden behind "show all" (0 = show all)."""

    def all_buttons(self) -> list[CardButton]:
        """The card's own buttons plus those of its open (not done) rows."""
        return list(self.buttons) + [b for r in self.rows if not r.done for b in r.buttons]


@dataclass
class Notice:
    """How a proactive message should notify (notifications v2). Every field is optional; channels that
    know nothing about it ignore it. See `core/notice.py` for the kinds, tiers and defaults."""

    kind: str = ""
    """needs_you | time_critical | safety | conversation | report | nudge | progress."""
    tier: str = ""
    """act_now | for_you | whenever (default by kind)."""
    open: str = ""
    """Where a tap goes: today | learn | money | chat | task:<id> | a route."""
    title: str = ""
    """Notification title (the message text is the body); empty = the channel derives one."""
    body: str = ""
    silent: bool = False
    """A silent copy: no ping, no mention (Discord copy when the app got the notification)."""
    job: dict[str, Any] | None = None
    """Progress entries: {"id", "agent", "state", "elapsed", "done"}; updated in place, never buzzes."""
    live: dict[str, Any] | None = None
    """Live leave-by: {"id", "depart_at", ...} (see docs/app-api.md); the same id updates one notification
    in place, state "done" ends it. Only the app shows it."""
    inbox: str = ""
    """Action inbox kind (approval | question | calendar | nightshift | digest | invite); "" = derived."""
    inbox_id: str = ""
    """Id of the action-inbox item this notice is about (`GET /inbox`), so a tap opens it; "" = none."""
    inbox_ask: bool | None = None
    """Whether this card is a real ask for the action inbox (True/False); None = classified by its buttons
    (`app_api/inbox_rules.py`). The chat shows the buttons either way."""
    auto_open: float | None = None
    """Files in this message open on the phone by themselves up to this size in MB (app only)."""
    rings: bool = False
    """A reminder the user set for a certain time: quiet hours do not hold it (server side only)."""


@dataclass
class OutgoingMessage:
    chat_id: str
    text: str
    reply_to: str | None = None
    card: Card | None = None
    """Rich rendering of `text` for channels that support it; `text` stays the full fallback."""
    files: list[Path] = field(default_factory=list)
    """Local files to upload with the message (channels without uploads ignore them)."""
    importance: Importance | None = None
    """Notification hint for channels that notify (e.g. the app); None = the channel decides."""
    notice: Notice | None = None
    """Kind / tier / deep link of a proactive message (optional; older producers leave it None)."""


MessageHandler = Callable[[IncomingMessage], Awaitable[None]]


class ChannelRefused(RuntimeError):
    """The service refuses this channel's settings (e.g. an invalid token): `start` raises it when trying
    again or restarting cannot help. The message says what to check."""


@runtime_checkable
class Channel(Protocol):
    name: str

    async def start(self, on_message: MessageHandler) -> None:
        """Connect and call `on_message` for each incoming message. Runs until stopped."""
        ...

    async def stop(self) -> None: ...

    async def send(self, msg: OutgoingMessage) -> list[str]:
        """Post the message (split if needed); returns the IDs of the posted chunks."""
        ...

    def typing(self, chat_id: str) -> AbstractAsyncContextManager[None]:
        """Show a 'typing…' indicator while the context is open."""
        ...

    async def ask_buttons(
        self,
        chat_id: str,
        text: str,
        options: list[str],
        on_choice: Callable[[str], Awaitable[None]],
        timeout: float = 600,
    ) -> None:
        """Post `text` with one button per option and return at once. When an allowed user clicks,
        call `on_choice(label)` once and disable the buttons; on timeout just disable them."""
        ...

    async def edit(self, chat_id: str, message_id: str, text: str) -> bool:
        """Replace the text of a message this bot posted; False if it no longer exists."""
        ...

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
    ) -> list[str]:
        """Like `send` (split if needed), with action buttons on the last chunk. Each click by an allowed
        user calls `on_action(label)`; buttons stay usable until `timeout` (or the first click if
        `once`). With `card`, channels that can render it post the card instead (actions not placed by
        its buttons are appended). `files` are uploaded along (ignored by channels without uploads).
        Optional keyword ``durable`` ({key: action id}, core/actions.py): channels that keep it resolve
        those buttons from the stored action once the in-memory callback is gone (after a restart).
        Returns the posted message IDs."""
        ...


ActionCallback = Callable[[], Awaitable[None]]
CardSent = Callable[[list[str] | None, Card | None], Awaitable[None]]
"""(message ids, the card as posted) after a card went out; (None, None) when it was not shown."""


async def send_with_actions(
    channel: Channel,
    chat_id: str,
    text: str,
    actions: dict[str, ActionCallback] | None = None,
    reply_to: str | None = None,
    card: Card | None = None,
    files: list[Path] | None = None,
    importance: Importance | None = None,
    once: bool = False,
    notice: Notice | None = None,
) -> list[str]:
    """Post `text` with buttons (label -> callback); plain `send` when there are none or the channel
    has no buttons. `card` is passed along for channels that render cards, `files` for uploads,
    `importance` for channels whose `send_actions` takes it (notification hint); `once`: the first
    click closes the buttons."""
    send_actions = getattr(channel, "send_actions", None)
    if not actions or send_actions is None:
        msg = OutgoingMessage(
            chat_id,
            text,
            reply_to=reply_to,
            card=card,
            files=list(files or []),
            importance=importance,
            notice=notice,
        )
        return await channel.send(msg) or []
    acts = dict(actions)

    async def on_action(label: str) -> None:
        cb = acts.get(label)
        if cb is not None:
            await cb()

    extra: dict[str, Any] = {"card": card} if card is not None else {}
    if files:
        extra["files"] = list(files)
    if importance is not None and takes_kwarg(send_actions, "importance"):
        extra["importance"] = importance
    if notice is not None and takes_kwarg(send_actions, "notice"):
        extra["notice"] = notice
    if once:
        extra["once"] = True
    from .actions import durable_ids

    if (ids := durable_ids(acts)) and takes_kwarg(send_actions, "durable"):
        extra["durable"] = ids
    return await send_actions(chat_id, text, list(acts), on_action, reply_to=reply_to, **extra) or []


def takes_kwarg(fn: Callable[..., Any], name: str) -> bool:
    """Whether `fn` accepts keyword `name` (optional extensions of the Channel protocol)."""
    try:
        params = inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return False
    return name in params or any(p.kind is p.VAR_KEYWORD for p in params.values())


CommandHandler = Callable[[IncomingMessage, str], Awaitable[str]]
"""(message, argument text) -> reply text."""


def admin_only(handler: CommandHandler) -> CommandHandler:
    """Mark a router command as admin-only: on a user instance (``instance.role: user``) it is hidden from
    /help and the slash list and answered with a friendly refusal (core/router.py)."""

    async def guarded(msg: IncomingMessage, arg: str) -> str:
        return await handler(msg, arg)

    guarded.admin_only = True  # type: ignore[attr-defined]
    guarded.__wrapped__ = handler  # type: ignore[attr-defined]
    return guarded


def is_admin_only(handler: object) -> bool:
    return bool(getattr(handler, "admin_only", False))


@dataclass
class AppContext:
    settings: Settings
    channels: dict[str, Channel] = field(default_factory=dict)

    async def send(self, channel: str, chat_id: str, text: str) -> None:
        await self.channels[channel].send(OutgoingMessage(chat_id=chat_id, text=text))


class Plugin:
    """Base class for plugins (loader arrives in Phase 3). Override what you need."""

    name: str = "plugin"

    def setup(self, ctx: AppContext, config: dict[str, Any]) -> None:
        self.ctx = ctx
        self.config = config

    def tools(self) -> list[Any]:
        """SDK MCP tools (from `claude_agent_sdk.tool`) exposed to the master agent."""
        return []

    def prompt_fragment(self) -> str | None:
        return None

    def commands(self) -> dict[str, CommandHandler]:
        return {}

    async def on_incoming(self, msg: IncomingMessage) -> IncomingMessage:
        return msg

    async def on_outgoing(self, msg: OutgoingMessage) -> OutgoingMessage:
        return msg
