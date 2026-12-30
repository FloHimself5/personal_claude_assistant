"""The party feature: "party party" on the kiosk, in the app or any chat (docs/fastpath.md)."""

from __future__ import annotations

from ..config import PartyConfig
from ..core.feature import BackgroundTask, ChatRef, Feature, FeatureContext, Intercept, McpServer
from ..core.kiosk import is_kiosk_session
from ..plugs.quiet import common_dir
from .service import PartyService


class PartyFeature(Feature):
    name = "party"
    config_model = PartyConfig
    config_section = "party"

    def __init__(self) -> None:
        self.svc: PartyService | None = None

    def build(self, ctx: FeatureContext, cfg: PartyConfig) -> PartyService:
        from ..usersettings.feature import reply_language

        folder = common_dir(ctx.settings, ctx.data_dir)
        self.svc = PartyService(cfg, folder, lambda: reply_language(ctx.settings))
        return self.svc

    def started(self, ctx: FeatureContext) -> None:
        # not `after = ("plugs",)`: this intercept has to come before the evening journal's, which takes any
        # text for its answer, while the plugs are built late (they need other features)
        if self.svc:
            self.svc.bind(ctx.get("plugs"), ctx.get("smarthome"))

    def intercepts(self) -> list[Intercept]:
        return [self.svc.handle] if self.svc else []

    def turn_servers(self, chat: ChatRef) -> dict[str, McpServer]:
        if not self.svc or not self.svc.names or not is_kiosk_session(chat.key):
            return {}
        from .kiosk_tool import create_party_server

        return {"kiosk_party": create_party_server(self.svc, chat.key)}

    def background(self) -> list[BackgroundTask]:
        return [self.svc.background] if self.svc else []

    async def close(self) -> None:
        if self.svc:
            await self.svc.close()
