# ruff: noqa: E501
"""The us feature: two Jarvis, one couple (share point `us`, ``<root>/shared/us/us.db``).

Active only for a member of ``instances.yaml shared.us`` (non-members: feature off). Surprises live in the
instance's own ``data/us_private.db``, never in the share point."""

import logging
from datetime import date, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException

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
        self.svc.messages = ctx.get("messages")
        warnings = ctx.get("warnings")
        if warnings is not None:
            self.svc.weather = warnings.briefing
        log.info("us on (%d members)", len(names))
        return self.svc

    def started(self, ctx: FeatureContext) -> None:
        svc, agent = self.svc, ctx.agent
        if svc is None:
            return
        svc.interests = ctx.get("interests")
        if agent is not None and hasattr(agent, "oneshot"):

            async def oneshot(prompt: str, ref: str) -> str:
                return await agent.oneshot(prompt, source="us", ref=ref, minimal=True) or ""

            svc.oneshot = oneshot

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

    def week_items(self, start: date, days: int) -> list[dict[str, Any]]:
        return self.svc.week_items(start, days) if self.svc is not None else []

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

        @router.get("/us/presence")
        @router.post("/us/presence/share")
        @router.post("/us/presence/pause")
        @router.post("/us/presence/resume")
        async def us_presence_gone(device: Authed) -> dict[str, Any]:
            """Only for apps up to 0.8.15: nobody's whereabouts are shared any more, whatever is asked."""
            me = {"state": "off", "eta_min": None, "paused": False, "paused_until": None}
            return {"share": False, "me": me, "partner": None}

        @router.get("/us/bucket")
        async def us_bucket(device: Authed) -> dict[str, Any]:
            """{deck, matches, done} for this person; never the partner's votes."""
            b = svc.bucket
            return {
                "deck": b.deck(),
                "matches": b.matches(),
                "done": [r for r in b.matches(True) if r["done_at"]],
            }

        @router.post("/us/bucket")
        async def us_bucket_add(body: dict[str, Any], device: Authed) -> dict[str, Any]:
            try:
                i = svc.bucket.add(
                    str(body.get("title", "")),
                    str(body.get("kind", "try")),
                    svc.now(),
                    str(body.get("link", "")),
                )
            except ValueError as e:
                raise HTTPException(400, str(e)) from e
            return {"id": i}

        @router.post("/us/bucket/{item_id}/swipe")
        async def us_bucket_swipe(item_id: int, body: dict[str, Any], device: Authed) -> dict[str, Any]:
            try:
                return {"match": svc.bucket.swipe(item_id, str(body.get("vote", "")), svc.now())}
            except (ValueError, LookupError) as e:
                raise HTTPException(400, str(e)) from e

        @router.post("/us/bucket/{item_id}/done")
        async def us_bucket_done(item_id: int, body: dict[str, Any], device: Authed) -> dict[str, Any]:
            try:
                return svc.bucket.done(
                    item_id, svc.now(), str(body.get("note", "")), str(body.get("link", ""))
                )
            except (ValueError, LookupError) as e:
                raise HTTPException(400, str(e)) from e

        @router.get("/us/date/proposals")
        async def us_date_proposals(device: Authed) -> dict[str, Any]:
            return {"proposals": await svc.planner.propose()}

        @router.post("/us/date/ask")
        async def us_date_ask(body: dict[str, Any], device: Authed) -> dict[str, Any]:
            props = await svc.planner.propose()
            n = int(body.get("n", 1))
            if not 1 <= n <= len(props):
                raise HTTPException(400, "no such proposal")
            try:
                return {"text": await svc.planner.ask(props[n - 1], bool(body.get("surprise")))}
            except ValueError as e:
                raise HTTPException(400, str(e)) from e

    async def close(self) -> None:
        if self.svc is not None:
            self.svc.store.close()
            self.svc.private.close()
