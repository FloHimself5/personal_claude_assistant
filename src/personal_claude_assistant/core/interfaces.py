"""Channel-agnostic core types. Channels and plugins only depend on this module."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

if TYPE_CHECKING:
    from ..config import Settings


@dataclass
class Attachment:
    filename: str
    url: str
    content_type: str | None = None
    size: int = 0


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
    """Set when the message was written inside a thread (used later for job threads)."""
    is_dm: bool = False
    author_name: str = ""
    attachments: list[Attachment] = field(default_factory=list)

    @property
    def session_key(self) -> str:
        """One conversation per channel + chat."""
        return f"{self.channel}:{self.chat_id}"


@dataclass
class OutgoingMessage:
    chat_id: str
    text: str
    reply_to: str | None = None


MessageHandler = Callable[[IncomingMessage], Awaitable[None]]


@runtime_checkable
class Channel(Protocol):
    name: str

    async def start(self, on_message: MessageHandler) -> None:
        """Connect and call `on_message` for each incoming message. Runs until stopped."""
        ...

    async def stop(self) -> None: ...

    async def send(self, msg: OutgoingMessage) -> None: ...

    def typing(self, chat_id: str) -> AbstractAsyncContextManager[None]:
        """Show a 'typing…' indicator while the context is open."""
        ...

    async def create_thread(self, chat_id: str, title: str) -> str:
        """Create a thread under `chat_id`; returns the new thread's chat_id (same chat_id if no threads)."""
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


CommandHandler = Callable[[IncomingMessage, str], Awaitable[str]]
"""(message, argument text) -> reply text."""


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
