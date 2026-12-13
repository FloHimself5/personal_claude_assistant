"""OverviewFeature: `/status all [group]`, overview_get / automation_set_level, `GET /status/overview`."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from ..config import OverviewConfig
from ..core.feature import ApiDeps, ChatRef, Feature, FeatureContext, McpServer
from ..core.interfaces import CommandHandler, IncomingMessage
from . import service
from .levels_chat import LevelChanger

if TYPE_CHECKING:
    from fastapi import APIRouter


class OverviewFeature(Feature):
    name = "overview"
    config_model = OverviewConfig
    config_section = "overview"
    app_capability = "overview"
    after = ("autonomy", "usersettings", "us", "location", "admin_console")

    def __init__(self) -> None:
        self.ctx: FeatureContext | None = None
        self.src: service.Sources | None = None
        self.changer: LevelChanger | None = None
        self._all: list[str] | None = None

    def build(self, ctx: FeatureContext, cfg: OverviewConfig) -> Any:
        self.ctx = ctx
        inst = ctx.settings.instance
        own = inst.name or ctx.settings.base_dir.name

        def autonomy() -> Any:
            return ctx.get("autonomy")

        self.src = service.Sources(
            all_features=self.all_features,
            active_features=lambda: {a.feature.name for a in ctx.active} | {"overview"},
            autonomy=autonomy,
            settings_svc=lambda: ctx.get("usersettings"),
            location=lambda: ctx.get("location"),
            us=lambda: ctx.get("us"),
            instance=own,
        )
        self.changer = LevelChanger(
            autonomy, ctx.settings.base_dir, own, ctx.channels, getattr(inst, "admin_name", "") or "the admin"
        )
        return self.src

    def all_features(self) -> list[str]:
        if self._all is None:
            from ..core.features_registry import load_features

            self._all = [f.name for f in load_features()]
        return self._all

    def lang(self) -> str:
        from ..usersettings.feature import reply_language

        return reply_language(self.ctx.settings) if self.ctx else "en"

    def prompt(self) -> str:
        from .tools import PROMPT

        return PROMPT

    def turn_servers(self, chat: ChatRef) -> dict[str, McpServer]:
        from .tools import create_overview_server

        assert self.src is not None and self.changer is not None and self.ctx is not None
        server, names = create_overview_server(
            self.src, self.changer, self.ctx.channels.get(chat.channel), chat.chat_id, self.lang()
        )
        return {"overview": (server, names)}

    def commands(self) -> dict[str, CommandHandler]:
        async def overview(msg: IncomingMessage, arg: str) -> str:
            assert self.src is not None
            return service.answer(self.src, self.lang(), arg)

        return {"overview": overview}

    def api_routes(self, router: APIRouter, deps: ApiDeps) -> None:
        from fastapi import Depends

        # Not `device: Annotated[Any, Depends(deps.auth)]`: this module postpones annotations, so FastAPI
        # could not resolve the local alias, took `device` for a query parameter and never checked the token.
        @router.get("/status/overview", dependencies=[Depends(deps.auth)])
        async def status_overview(lang: str = "") -> dict[str, Any]:
            """Grouped on/off overview of this instance (summary + detail lines per group)."""
            assert self.src is not None
            lg = lang if lang in ("en", "de") else self.lang()
            return {
                "instance": self.src.instance,
                "lang": lg,
                "groups": [
                    {"key": g.key, "title": g.title, "summary": g.summary, "lines": g.lines, **g.data}
                    for g in service.build(self.src, lg)
                ],
            }
