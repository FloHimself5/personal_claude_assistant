"""The workouts feature: gym logging in this instance's own ``<data_dir>/workouts.db`` (never a share point),
chat tools, `/workout`, the phone API, the weekly-review line and the optional partner summary."""

from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter

from ..config import WorkoutsConfig
from ..core.feature import ApiDeps, ChatRef, Collector, Feature, FeatureContext, McpServer
from ..core.interfaces import CommandHandler, IncomingMessage

log = logging.getLogger("assistant")


class WorkoutsFeature(Feature):
    name = "workouts"
    config_model = WorkoutsConfig
    config_section = "workouts"
    app_capability = "workouts"

    def __init__(self) -> None:
        self.svc: Any = None
        self.cfg = WorkoutsConfig()
        self.channels: dict[str, Any] = {}

    def build(self, ctx: FeatureContext, cfg: WorkoutsConfig) -> Any:
        from .cards import register_undo
        from .service import WorkoutService
        from .share import make_partner_hook
        from .store import WorkoutStore

        self.cfg, self.channels = cfg, ctx.channels
        clock = None
        if ctx.tz is not None:
            from datetime import datetime

            tz = ctx.tz

            def clock() -> datetime:
                return datetime.now(tz).replace(tzinfo=None)

        kw = {"clock": clock} if clock is not None else {}
        self.svc = WorkoutService(
            WorkoutStore(ctx.data_dir / cfg.db),
            unit=cfg.unit,
            stale_hours=cfg.stale_hours,
            share_partner=cfg.share_partner,
            **kw,
        )
        register_undo(self.svc, ctx.channels)
        try:
            if (hook := make_partner_hook(ctx.settings, self.svc)) is not None:
                self.svc.on_finish.append(hook)
        except Exception:  # noqa: BLE001 - sharing is optional
            log.exception("workouts: partner summary unavailable")
        return self.svc

    def prompt(self) -> str:
        from .tools import WORKOUTS_PROMPT

        return WORKOUTS_PROMPT

    def turn_servers(self, chat: ChatRef) -> dict[str, McpServer]:
        from .tools import create_workouts_server

        return {"workouts": create_workouts_server(self.svc, self.channels.get(chat.channel), chat.chat_id)}

    def commands(self) -> dict[str, CommandHandler]:
        svc = self.svc

        async def workout(msg: IncomingMessage, arg: str) -> str:
            a = arg.strip().lower()
            if a == "undo":
                return "🏋 " + svc.undo_last()
            if a in ("finish", "done", "fertig"):
                try:
                    s = svc.finish()
                except LookupError as e:
                    return f"🏋 {e}."
                await svc.finished(s)
                from .chatplan import proposal_lines

                tail = "".join(f"\n✓ {ln}" for ln in proposal_lines(svc, s))
                tail = f"\nNext time (tell the assistant to apply):{tail}" if tail else ""
                return f"🏋 Saved: {s['minutes']} min, {s['sets']} sets, {s['volume']:g} kg volume.{tail}"
            w = svc.active()
            head = f"Workout open since {w.started_at[11:16]}." if w else "No workout open."
            week = svc.week_line() or "No workouts this week yet."
            hint = "`/workout undo` removes the last entry, `/workout finish` saves the session."
            return f"🏋 {head}\n{week}\n{hint}"

        return {"workout": workout}

    def collectors(self) -> dict[str, Collector]:
        from ..routines.collectors import KINDS

        svc = self.svc
        out: dict[str, Collector] = {}
        if self.cfg.briefing_line:
            if "training_next" not in KINDS["briefing"]:
                KINDS["briefing"].append("training_next")

            async def training_next(ctx: Any, kind: str) -> Any:
                from .chatplan import next_up_line

                if svc is None or kind != "briefing":
                    return None
                line = next_up_line(svc, ctx.now.date())
                return [line] if line else None

            out["training_next"] = training_next
        if not self.cfg.weekly_line:
            return out
        if "workouts" not in KINDS["weekly"]:
            KINDS["weekly"].append("workouts")

        async def workouts(ctx: Any, kind: str) -> Any:
            if svc is None or kind != "weekly":
                return None
            line = svc.week_line(ctx.now.date())
            return [line] if line else None

        out["workouts"] = workouts
        return out

    def api_routes(self, router: APIRouter, deps: ApiDeps) -> None:
        from .api import register

        register(router, deps, self.svc, self.cfg.rest_seconds)

    async def close(self) -> None:
        if self.svc is not None:
            self.svc.store.close()
