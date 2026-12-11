"""The fastpath feature: an intercept in front of the agent for lights, shopping list, timers, reminders
and stock lookups (German + English templates); `/fast` lists the phrases. See docs/fastpath.md."""

from __future__ import annotations

from typing import Any

from ..config import FastpathConfig
from ..core.feature import Feature, FeatureContext, Intercept
from ..core.interfaces import CommandHandler, IncomingMessage


class FastPathFeature(Feature):
    name = "fastpath"
    config_model = FastpathConfig
    config_section = "fastpath"
    after = ("device_actions", "notes", "ideas", "lists", "workouts", "usersettings")

    def __init__(self) -> None:
        self.svc: Any = None

    def build(self, ctx: FeatureContext, cfg: FastpathConfig) -> Any:
        from .service import INTENTS, FastPath

        reminders = getattr(getattr(ctx.settings, "reminders", None), "enabled", False)
        wanted = {i for i in INTENTS if getattr(cfg.intents, i, False)}
        self.svc = FastPath(
            wanted,
            home=ctx.get("smarthome"),
            kitchen=ctx.get("kitchen"),
            todos=ctx.get("todos") if reminders else None,  # the reminders loop announces the todo
            timers_on_phone=ctx.get("device_actions") is not None,
            calendar=ctx.get("calendar"),
            notes=ctx.get("notes"),
            ideas=ctx.get("ideas"),
            lists=ctx.get("lists"),
            channels=ctx.channels,
            workouts=ctx.get("workouts"),
            settings=ctx.get("usersettings"),
        )
        return self.svc if self.svc.intents else None

    def intercepts(self) -> list[Intercept]:
        return [self.svc.handle]

    def commands(self) -> dict[str, CommandHandler]:
        async def fast(msg: IncomingMessage, arg: str) -> str:
            return self.svc.overview()

        return {"fast": fast}
