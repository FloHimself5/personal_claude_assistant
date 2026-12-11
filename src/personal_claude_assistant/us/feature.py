# ruff: noqa: E501
"""The us feature: two Jarvis, one couple (share point `us`, ``<root>/shared/us/us.db``).

Active only for a member of ``instances.yaml shared.us`` (non-members: feature off). Surprises live in the
instance's own ``data/us_private.db``, never in the share point."""

import logging
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends

from ..config import UsConfig
from ..core.feature import ApiDeps, BackgroundTask, Feature, FeatureContext, McpServer
from ..core.interfaces import CommandHandler
from ..core.notice import tagged

log = logging.getLogger("assistant")

DB_NAME = "us.db"
PRIVATE_DB = "us_private.db"


class UsFeature(Feature):
    name = "us"
    after = ("calendar",)
    config_model = UsConfig
    config_section = "us"
    app_capability = "us"
    share_point = "us"

    def __init__(self) -> None:
        self.svc: Any = None

    def build(self, ctx: FeatureContext, cfg: UsConfig) -> Any:
        settings = ctx.settings
        if not settings.instance.managed:
            return None
        from ..core.quiet import QuietHours
        from ..instances.registry import load
        from ..instances.shared import members, shared_dir
        from .service import UsService
        from .store import PrivateStore, UsStore

        me = settings.base_dir.name
        shared = shared_dir("us", me)
        if shared is None:
            return None  # not a member of the share point
        try:
            people = {i.name: i.display_name for i in load()}
        except Exception:  # noqa: BLE001 - a broken registry must not stop the instance
            people = {}
        names = members("us") or [me]
        q = settings.notify.quiet_hours
        notify = ctx.notify

        async def post(text, actions=None, *, card=None, importance=None, once=False):
            if notify is not None:
                return await notify.send(
                    text, actions, card=card, importance=importance, once=once, kind="nudge", open="chat"
                )
            if ctx.alert is not None:
                await tagged(ctx.alert, "nudge", open="chat")(text, actions)
            return []

        self.svc = UsService(
            UsStore(shared / DB_NAME, me),
            PrivateStore(ctx.data_dir / PRIVATE_DB),
            me,
            {n: people.get(n) or n.capitalize() for n in names},
            post,
            cfg,
            ctx.tz,
            ctx.get("calendar"),
            QuietHours(q.start, q.end) if q is not None else None,
        )
        log.info("us on (%d members)", len(names))
        return self.svc

    def prompt(self) -> str:
        from .tools import US_PROMPT

        return US_PROMPT

    def mcp_servers(self) -> dict[str, McpServer]:
        from .tools import create_us_server

        return {"us": create_us_server(self.svc)}

    def commands(self) -> dict[str, CommandHandler]:
        return {"us": self.svc.command}

    async def turn_context(self, chat_key: str, now: datetime) -> str | None:
        return await self.svc.turn_context() if self.svc is not None else None

    def today_items(self, now: datetime) -> list[dict[str, Any]]:
        return self.svc.today_items(now) if self.svc is not None else []

    def background(self) -> list[BackgroundTask]:
        return [self.svc.run]

    def api_routes(self, router: APIRouter, deps: ApiDeps) -> None:
        Authed = Annotated[Any, Depends(deps.auth)]
        svc = self.svc

        @router.get("/us/countdowns")
        async def us_countdowns(device: Authed, days: int = 365) -> dict[str, Any]:
            """Upcoming dates for a widget: {countdowns: [{id, title, kind, date, days, years, shared}]}."""
            if svc.paused:
                return {"countdowns": []}
            return {"countdowns": svc.countdowns(horizon=max(1, min(days, 800)))}

    async def close(self) -> None:
        if self.svc is not None:
            self.svc.store.close()
            self.svc.private.close()
