"""SmarthomeAutoFeature: lights on when you arrive home after dark, off when you leave
(smarthome/automations.py). Needs smarthome and location."""

from __future__ import annotations

import logging
from typing import Any

from ..config import SmarthomeConfig
from ..core.feature import BackgroundTask, ChatRef, Feature, FeatureContext, Intercept, McpServer
from ..core.interfaces import CommandHandler, IncomingMessage

log = logging.getLogger(__name__)


class SmarthomeAutoFeature(Feature):
    name = "smarthome_auto"
    config_model = SmarthomeConfig
    config_section = "smarthome"

    def __init__(self) -> None:
        self.svc: Any = None
        self._unsub: Any = None

    def enabled(self, cfg: Any) -> bool:
        return bool(cfg.enabled and cfg.auto.enabled)

    def build(self, ctx: FeatureContext, cfg: SmarthomeConfig) -> Any | None:
        home, location = ctx.get("smarthome"), ctx.get("location")
        if home is None or location is None:
            return None
        from ..core import events as core_events
        from ..location.store import ZoneEvent
        from .automations import HomeLights

        inst = ctx.settings.instance
        self.svc = HomeLights(
            home,
            cfg.auto,
            location,
            ctx.tz,
            cfg.hue.credentials.parent / "auto-claims.json",
            is_admin=inst.role == "admin",
        )
        self.svc.register()
        self._unsub = core_events.bus().subscribe(ZoneEvent, self.svc.on_zone)
        return self.svc


class ColourGlideFeature(Feature):
    """The light mode "Colour glide": phrases, tool ``light_glide``, its loop (smarthome/glide.py)."""

    name = "smarthome_glide"
    config_model = SmarthomeConfig
    config_section = "smarthome"

    def __init__(self) -> None:
        self.home: Any = None
        self.talk: Any = None

    def enabled(self, cfg: Any) -> bool:
        return bool(cfg.enabled and cfg.glide.enabled)

    def build(self, ctx: FeatureContext, cfg: SmarthomeConfig) -> Any | None:
        self.home = ctx.get("smarthome")
        if self.home is None:
            return None
        from ..usersettings.feature import reply_language
        from .glide import ColourGlide
        from .glide_talk import GlideTalk

        folder = cfg.hue.credentials.parent  # one per bridge, shared by the instances of the home
        folder = folder if folder.is_absolute() else ctx.data_dir / folder
        self.home.glide = ColourGlide(self.home, cfg.glide, folder, ctx.tz)
        self.talk = GlideTalk(self.home, cfg.glide, lambda: reply_language(ctx.settings))
        return self.home.glide

    def prompt(self) -> str | None:
        from .glide_talk import GLIDE_PROMPT

        return GLIDE_PROMPT

    def mcp_servers(self) -> dict[str, McpServer]:
        from .glide_talk import create_glide_server

        return {"homeglide": create_glide_server(self.talk)}

    def turn_servers(self, chat: ChatRef) -> dict[str, McpServer]:
        from ..core.kiosk import is_kiosk_session
        from .glide_talk import create_kiosk_glide_server

        return {"kiosk_glide": create_kiosk_glide_server(self.talk)} if is_kiosk_session(chat.key) else {}

    def intercepts(self) -> list[Intercept]:
        return [self.talk.handle]

    def background(self) -> list[BackgroundTask]:
        return [self.home.glide.background]


class SmarthomeGroupsFeature(Feature):
    """Light group aliases from chat: tool ``light_group`` and ``/lightgroup`` (smarthome/groups.py)."""

    name = "smarthome_groups"
    config_model = SmarthomeConfig
    config_section = "smarthome"
    after = ("smarthome_auto",)

    def __init__(self) -> None:
        self.mgr: Any = None
        self.settings: Any = None
        self.channels: dict[str, Any] = {}

    def enabled(self, cfg: Any) -> bool:
        return bool(cfg.enabled)

    def build(self, ctx: FeatureContext, cfg: SmarthomeConfig) -> Any | None:
        home = ctx.get("smarthome")
        if home is None:
            return None
        from .groups import AliasManager

        self.settings, self.channels = ctx.settings, ctx.channels
        inst = ctx.settings.instance
        # the household's display may name groups of the home's own lamps; they are kept in its own folder
        role = "admin" if inst.household else inst.role
        self.mgr = AliasManager(home, ctx.settings.base_dir, role, ctx.channels)
        self.mgr.register()
        return self.mgr

    def prompt(self) -> str | None:
        from .groups import GROUPS_PROMPT

        return GROUPS_PROMPT

    def turn_servers(self, chat: ChatRef) -> dict[str, McpServer]:
        from ..usersettings.feature import reply_language
        from .groups import create_group_server

        server = create_group_server(
            self.mgr, self.channels.get(chat.channel), chat.chat_id, reply_language(self.settings)
        )
        return {"homegroups": server}

    def commands(self) -> dict[str, CommandHandler]:
        from ..usersettings.feature import reply_language
        from .groups import parse_group_arg

        async def lightgroup(msg: IncomingMessage, arg: str) -> str:
            lang = reply_language(self.settings)
            name, members = parse_group_arg(arg)
            channel = self.channels.get(msg.channel)
            if not name:
                lines = [f"{n}: {', '.join(m)}" for n, m in self.mgr.svc.aliases.items()]
                usage = "/lightgroup <name> = <light>, <light> · /lightgroup remove <name>"
                return "\n".join([*lines, usage])
            if not members and name.lower().startswith(("remove ", "delete ", "loesche ")):
                return await self.mgr.change("remove", name.split(None, 1)[1], [], channel, msg.chat_id, lang)
            return await self.mgr.change("set", name, members, channel, msg.chat_id, lang)

        return {"lightgroup": lightgroup, "lichtgruppe": lightgroup}
