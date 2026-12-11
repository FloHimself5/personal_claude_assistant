"""Update canary feature: weekly background check, `/updates`. Admin instance only; off by default."""

from __future__ import annotations

import logging
from typing import Any

from ..config import UpdateCanaryConfig
from ..core.autonomy import ActionKind, register_kind
from ..core.feature import BackgroundTask, Feature, FeatureContext
from ..core.interfaces import Card, CommandHandler, admin_only
from ..core.notice import make_notice
from ..debugger.nightly import FileLock
from .service import KIND

log = logging.getLogger("assistant")


class UpdateCanaryFeature(Feature):
    name = "update_canary"
    config_model = UpdateCanaryConfig
    config_section = "update_canary"

    def __init__(self) -> None:
        self.svc: Any = None

    def build(self, ctx: FeatureContext, cfg: UpdateCanaryConfig) -> Any:
        from ..debugger.nightly import lock_path
        from .service import UpdateCanary

        settings, notify = ctx.settings, ctx.notify
        if notify is None or settings.instance.role == "user":
            return None  # the admin's job

        async def post(text: str, actions: Any, card: Card) -> None:
            await notify.send(
                text,
                actions,
                card=card,
                importance="normal",
                notice=make_notice("report", open="chat", inbox="update_canary"),
                audience="system",
            )

        night = ctx.get("nightshift")
        repo = (cfg.repo or settings.base_dir).expanduser()
        self.svc = UpdateCanary(
            cfg,
            repo,
            ctx.data_dir,
            post,
            lock=FileLock(lock_path(ctx.data_dir).with_name("update_canary.lock")),
            busy=(lambda: bool(night.active)) if night is not None else None,
        )
        inst = settings.instance
        if inst.managed:
            from ..instances.ops import spawn_restart

            own = settings.base_dir.name
            self.svc.restart = lambda: spawn_restart(own)
        svc = self.svc

        async def apply_update(payload: dict[str, Any]) -> None:
            await svc.apply(str(payload.get("branch") or ""))

        register_kind(
            ActionKind(
                KIND,
                reversible=False,
                max_level="ask",
                default_level="ask",
                title="Apply a tested security update",
            ),
            do=apply_update,
        )
        log.info("update canary on (%s %s)", cfg.day, cfg.time)
        return self.svc

    def commands(self) -> dict[str, CommandHandler]:
        return {"updates": admin_only(self.svc.command)} if self.svc else {}

    def background(self) -> list[BackgroundTask]:
        return [self.svc.run] if self.svc else []
