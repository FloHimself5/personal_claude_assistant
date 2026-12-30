"""The `Feature` contract: one object per feature package (built-in or third-party plugin).

Core only knows this module; the wiring phases loop over the enabled, registered features and merge their
contributions (tools, commands, routes, flags, background tasks, ...) into the same places the hand-wiring
uses. Every contribution point defaults to a no-op, so a feature overrides only what it needs. See
docs/plugins.md.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import date, datetime, tzinfo
from pathlib import Path
from typing import TYPE_CHECKING, Any, ClassVar

from .interfaces import Channel, CommandHandler, IncomingMessage, OutgoingMessage

if TYPE_CHECKING:
    from fastapi import APIRouter
    from pydantic import BaseModel

McpServer = tuple[Any, list[str]]
"""(in-process MCP server, allowed tool names) as the master agent takes it."""
BackgroundTask = Callable[[asyncio.Event], Awaitable[None]]
"""`async def run(stop: asyncio.Event)`: loops until `stop` is set; cancelled on shutdown otherwise."""
IncomingHook = Callable[[IncomingMessage], Awaitable[None]]
ReplyHook = Callable[[str, str, str, list[str], bool], Awaitable[None]]
"""(channel, chat_id, reply_text, sent_message_ids, user_turn) after a reply was posted."""
Intercept = Callable[[IncomingMessage], Awaitable[str | OutgoingMessage | None]]
"""Answers a plain-text message without a model turn: None = not handled (the message goes on to the agent),
a reply text / message = handled (the router posts it), "" = handled and already replied."""
Collector = Callable[[Any, str], Awaitable[Any]]
"""Briefing collector: (CollectCtx, kind) -> fact | None (see routines/collectors.py)."""
DoctorCheck = Callable[[], Awaitable[Any]]


@dataclass
class ChatRef:
    """The chat a per-turn tool server serves (already mapped through the proactive-chat rules)."""

    channel: str
    chat_id: str
    key: str  # session key "<channel>:<chat_id>"


@dataclass
class FeatureContext:
    """What a feature may use while building; filled by the wiring."""

    settings: Any
    channels: dict[str, Channel]
    data_dir: Path
    tz: tzinfo | None = None
    alert: Callable[..., Awaitable[None]] | None = None  # proactive post to the user (notify.target)
    services: dict[str, Any] = field(default_factory=dict)  # name -> service of other active features
    agent: Any = None  # the MasterAgent; None until it exists (see Feature.started)
    notify: Any = None  # core/notify.Notify: send(text, actions, card=, importance=)
    active: list[Any] = field(default_factory=list)  # built features so far (wiring ActiveFeature)

    def get(self, name: str) -> Any | None:
        """Another feature's service (e.g. "location"), None when that feature is off."""
        return self.services.get(name)


@dataclass
class ApiDeps:
    """Handed to `Feature.api_routes`: add routes to `router` (prefix /api/v1) and guard them with `auth`."""

    auth: Callable[..., Any]  # FastAPI dependency: `device: Annotated[Any, Depends(deps.auth)]`
    channel: Any = None  # the app channel (broadcast events to the phone)


@dataclass
class DashboardPanel:
    title: str
    render: Callable[[], str]  # HTML fragment


class Feature:
    """Base class. Subclass, set `name`, override what you contribute, register (see features_registry)."""

    name: ClassVar[str] = ""
    """Registry key; also the config key (`plugins.<name>` for third-party features)."""
    config_model: ClassVar[type[BaseModel] | None] = None
    """Pydantic model validating the config section; None = raw dict."""
    config_section: ClassVar[str | None] = None
    """Settings attribute holding the config (built-ins: "kitchen"); None = `plugins.<name>`."""
    after: ClassVar[tuple[str, ...]] = ()
    """Soft dependencies (feature names): built first when present."""
    app_capability: ClassVar[str | None] = None
    """Key set to true in the /api/v1/status `features` map while this feature is active."""
    share_point: ClassVar[str | None] = None
    """Name under which `jarvis-instances share` may share this feature's data between instances."""

    def enabled(self, cfg: Any) -> bool:
        return bool(cfg.get("enabled", False) if isinstance(cfg, dict) else getattr(cfg, "enabled", False))

    def build(self, ctx: FeatureContext, cfg: Any) -> Any | None:
        """Create the service. None = unavailable (the feature is skipped). Default: the config itself."""
        return cfg

    def started(self, ctx: FeatureContext) -> None:
        """The MasterAgent exists (`ctx.agent`): late wiring that needs it."""

    # -- contribution points (all optional) ------------------------------------------------------
    def prompt(self) -> str | None:
        return None

    def mcp_servers(self) -> dict[str, McpServer]:
        """Always-attached MCP servers: name -> (server, allowed tool names)."""
        return {}

    def turn_servers(self, chat: ChatRef) -> dict[str, McpServer]:
        """MCP servers built per turn for one chat (e.g. tools that post cards to it)."""
        return {}

    def commands(self) -> dict[str, CommandHandler]:
        """Direct `/commands` (no model turn)."""
        return {}

    def api_routes(self, router: APIRouter, deps: ApiDeps) -> None:
        """Add phone-API routes (mounted under /api/v1 with the same device auth)."""

    def dashboard_routes(self, app: Any) -> None:
        """Add routes to the dashboard FastAPI app itself (e.g. an OAuth callback;
        no dashboard auth is applied, so the route must protect itself)."""

    def dashboard_panels(self) -> list[DashboardPanel]:
        return []

    def collectors(self) -> dict[str, Collector]:
        """Briefing collectors by name (referenced from the routine config)."""
        return {}

    def background(self) -> list[BackgroundTask]:
        return []

    def doctor_checks(self) -> dict[str, DoctorCheck]:
        """Label -> async check returning a doctor `Check`."""
        return {}

    def incoming_hooks(self) -> list[IncomingHook]:
        return []

    def reply_hooks(self) -> list[ReplyHook]:
        return []

    def intercepts(self) -> list[Intercept]:
        """Handle a plain-text message locally before it reaches the agent (e.g. the fast path).
        Kiosk messages skip it unless the function has the attribute `kiosk_safe = True`: only for something
        that anybody in the room may do and that never touches the owner's data (see party/)."""
        return []

    def today_items(self, now: datetime) -> list[dict[str, Any]]:
        """Items for the phone Today feed (``{time, kind, title, detail, done}``); [] = none."""
        return []

    def week_items(self, start: date, days: int) -> list[dict[str, Any]]:
        """Notable items for the phone's "This week" card, on the `days` days from `start` (tomorrow):
        ``{date: ISO day, time: "HH:MM"|None, kind, title, detail}``; [] = none."""
        return []

    def inbox_items(self) -> list[dict[str, Any]]:
        """Things waiting for the user's decision that are not chat cards (action inbox):
        ``{id, kind, title, body, actions: [], open}``; [] = none. Optional: ``urgency`` (high|normal|low),
        ``created`` (epoch s, oldest first), ``answer`` (``{kind: approve_deny|options|text}``
        the client renders inline, handled by `inbox_answer`), ``fp`` (content fingerprint: a
        dismissed item returns when it changes; default = hash of kind/title/body) and ``open_action``
        (``settle | review | open``). Every item can be snoozed and dismissed with no extra code."""
        return []

    async def inbox_answer(self, item_id: str, answer: dict[str, Any]) -> str | None:
        """Answer one of this feature's `inbox_items` inline (`POST /inbox/<id>/answer`). `answer` is
        ``{kind: approve|deny|option|text, option_id?, text?}``. Return a label of what was done, or None
        when the item is not this feature's (or has no inline answer). Raise ``ValueError`` for a bad answer.
        The item must leave `inbox_items` afterwards."""
        return None

    async def turn_context(self, chat_key: str, now: datetime) -> str | None:
        """A line added to the user's turn (like the day context), e.g. `[immersion: ...]`; None = nothing."""
        return None

    async def close(self) -> None:
        """Shutdown: release resources (called in reverse build order, errors are logged)."""


def overrides(feature: Feature, method: str) -> bool:
    """True when `feature` replaces the default (no-op) implementation of `method`."""
    return getattr(type(feature), method) is not getattr(Feature, method)
