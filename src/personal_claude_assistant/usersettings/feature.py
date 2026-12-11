"""The usersettings feature: Jarvis reads and changes the user's settings from chat (tools settings_get /
settings_set / settings_where, the fast path, `/settings`), or points to where to change them (deep link in
the app). Catalog, tiers and schema: catalog.py; docs: docs/settings.md."""

from __future__ import annotations

import logging
from typing import Any

from ..config import UserSettingsConfig
from ..core.feature import ChatRef, Feature, FeatureContext, McpServer
from ..core.interfaces import CommandHandler, IncomingMessage

log = logging.getLogger("assistant")


def reply_language(settings: Any) -> str:
    from ..core.notice import stored_language

    return stored_language() or str(
        getattr(getattr(settings, "notifications", None), "language", "en") or "en"
    )


class UserSettingsFeature(Feature):
    name = "usersettings"
    config_model = UserSettingsConfig
    config_section = "usersettings"
    app_capability = "settings"
    after = ("tts", "connections", "admin_console", "notes", "learning", "health_weekly")

    def __init__(self) -> None:
        self.svc: Any = None
        self.channels: dict[str, Any] = {}
        self.settings: Any = None

    def build(self, ctx: FeatureContext, cfg: UserSettingsConfig) -> Any:
        from .reply import register_handlers
        from .service import SettingsService

        self.channels, self.settings = ctx.channels, ctx.settings
        conn = ctx.get("connections")
        console = ctx.get("admin_console")
        self.svc = SettingsService(
            ctx.settings,
            active=set(ctx.services),
            tts=ctx.get("tts"),
            commands=getattr(conn, "commands", None),
            notice_file=ctx.data_dir / "app_settings.json",
            audit=getattr(console, "audit", None),
            restart=self._restart_fn(ctx.settings, console),
        )
        register_handlers(self.svc, self.channels)
        return self.svc

    def started(self, ctx: FeatureContext) -> None:
        if self.svc is not None:
            self.svc.active = set(ctx.services)

    @staticmethod
    def _restart_fn(settings: Any, console: Any) -> Any:
        inst = getattr(settings, "instance", None)
        if not getattr(inst, "managed", False) or getattr(inst, "role", "admin") == "user":
            return None
        from ..instances.ops import spawn_restart

        name = settings.base_dir.name
        hook = getattr(console, "restart_requested", None)
        return lambda: spawn_restart(name, on_request=hook)

    def prompt(self) -> str:
        from .tools import PROMPT

        return PROMPT

    def turn_servers(self, chat: ChatRef) -> dict[str, McpServer]:
        from .tools import create_settings_server

        server, names = create_settings_server(
            self.svc, self.channels.get(chat.channel), chat.chat_id, chat.key, reply_language(self.settings)
        )
        return {"settings": (server, names)}

    def commands(self) -> dict[str, CommandHandler]:
        async def settings_cmd(msg: IncomingMessage, arg: str) -> str:
            return overview(self.svc, reply_language(self.settings), msg.channel == "app")

        return {"settings": settings_cmd}


def overview(svc: Any, lang: str = "en", app: bool = True) -> str:
    """`/settings`: what Jarvis may change, what it asks first, and what only you change (with where)."""
    from . import catalog

    de = lang == "de"
    groups: dict[str, list[str]] = {"change": [], "ask": [], "refer": []}
    for s in catalog.CATALOG.values():
        if svc is not None and not svc.available(s):
            continue
        tier = svc.effective_tier(s) if svc is not None else s.tier
        line = f"• {s.label(lang)} ({s.key})"
        if tier == "refer":
            line += f" — {s.path(lang)}"
        groups[tier].append(line)
    heads = {
        "change": "Ändere ich direkt (mit Rückgängig):" if de else "I change these directly (with Undo):",
        "ask": "Frage ich vorher:" if de else "I ask first:",
        "refer": "Nur du (ich zeige, wo):" if de else "Only you (I show where):",
    }
    out = ["⚙ " + ("Einstellungen" if de else "Settings")]
    for tier, lines in groups.items():
        if lines:
            out += ["", heads[tier], *lines]
    return "\n".join(out)
