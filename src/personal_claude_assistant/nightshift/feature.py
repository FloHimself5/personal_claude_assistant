"""The night shift feature: `/night`, a background scheduler, an incoming hook (good night / first morning
message), a dashboard page + panel. Off by default; enable on the owner's instance only."""

from __future__ import annotations

import html
import logging
from typing import Any

from ..config import NightShiftConfig
from ..core.feature import BackgroundTask, DashboardPanel, Feature, FeatureContext, IncomingHook
from ..core.interfaces import Card, CommandHandler, admin_only
from ..core.models import resolve_model
from ..core.notice import make_notice
from ..debugger.nightly import FileLock

log = logging.getLogger("assistant")


class NightShiftFeature(Feature):
    name = "nightshift"
    config_model = NightShiftConfig
    config_section = "nightshift"

    def __init__(self) -> None:
        self.svc: Any = None

    def build(self, ctx: FeatureContext, cfg: NightShiftConfig) -> Any:
        from .cli import SubprocessRunner
        from .service import NightShift, lock_path

        settings, notify = ctx.settings, ctx.notify
        if notify is None:
            return None

        async def post(text: str, actions: Any, card: Card) -> None:
            await notify.send(
                text,
                actions,
                card=card,
                importance="normal",
                notice=make_notice("report", open="chat", inbox="nightshift"),
            )

        async def post_ask(text: str, actions: Any, card: Card) -> None:
            await notify.send(
                text,
                actions,
                card=card,
                importance="normal",
                notice=make_notice("needs_you", open="chat", inbox_id="nightshift:ask"),
            )

        cfg.model = resolve_model(cfg.model, settings.delegation.models) or cfg.model
        repo = (cfg.repo or settings.base_dir).expanduser()
        from ..core.limits import RunSlots

        slots = RunSlots.for_instance()  # None outside instance mode: no cross-process cap
        self.svc = NightShift(
            cfg,
            repo,
            settings.data_dir,
            settings.logging.dir,
            post,
            runner=SubprocessRunner(),
            lock=FileLock(lock_path(settings.data_dir)),
            slots=slots,
            diff_url=settings.dashboard.public_url,
            post_ask=post_ask,
        )
        from ..board import alerts

        alerts.NIGHT_ACTIVE = lambda: self.svc.active
        log.info("night shift on (%s-%s, %s)", cfg.start, cfg.end, cfg.model)
        return self.svc

    def inbox_items(self) -> list[dict[str, Any]]:
        return self.svc.inbox_items() if self.svc else []

    async def inbox_answer(self, item_id: str, answer: dict[str, Any]) -> str | None:
        return await self.svc.inbox_answer(item_id, answer) if self.svc else None

    def commands(self) -> dict[str, CommandHandler]:
        return {"night": admin_only(self.svc.command)}

    def background(self) -> list[BackgroundTask]:
        return [self.svc.run]

    def incoming_hooks(self) -> list[IncomingHook]:
        return [self.svc.on_incoming]

    def dashboard_panels(self) -> list[DashboardPanel]:
        return [DashboardPanel("Night shift", lambda: f"<pre>{html.escape(self.svc.status_text())}</pre>")]

    def dashboard_routes(self, app: Any) -> None:
        import asyncio

        from fastapi import Depends
        from fastapi.responses import HTMLResponse

        from . import gitops

        @app.get("/nightshift", response_class=HTMLResponse, dependencies=[Depends(app.state.require_auth)])
        async def nightshift_page() -> str:
            svc = self.svc
            body = html.escape(svc.status_text())
            latest = svc.latest()
            if latest:
                d = await asyncio.to_thread(gitops.diff, svc.repo, svc.cfg.base_branch, latest)
                body += f"\n\n{html.escape(d)}"
            return (
                "<!doctype html><meta charset=utf-8><meta name=viewport content='width=device-width'>"
                f"<title>Night shift</title><pre style='white-space:pre-wrap'>{body}</pre>"
            )
