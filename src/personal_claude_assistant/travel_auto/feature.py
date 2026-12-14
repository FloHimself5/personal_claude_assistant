"""TravelAutoFeature: travel blocks, morning commute check, trip prep and birthday gift prep (service.py).
Needs at least the calendar (blocks, trips), the commute setup, or birthdays + todos; the rest is optional."""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

from ..config import TravelAutoConfig
from ..core.feature import BackgroundTask, Feature, FeatureContext

log = logging.getLogger("assistant")


def _memory_search(workspace: Any) -> Callable[[str], list[str]] | None:
    try:
        from ..memory.store import FactStore, default_db
    except Exception:  # noqa: BLE001
        return None

    def search(query: str) -> list[str]:
        store = FactStore(default_db(workspace))
        try:
            return [f.text for f in store.search(query, 8)]
        finally:
            store.close()

    return search


class TravelAutoFeature(Feature):
    name = "travel_auto"
    config_model = TravelAutoConfig
    config_section = "travel_auto"
    after = ("calendar", "lists", "todos", "birthdays", "notes", "driving", "transit", "warnings")

    def __init__(self) -> None:
        self.svc: Any = None

    def build(self, ctx: FeatureContext, cfg: TravelAutoConfig) -> Any | None:
        from .service import TravelAuto
        from .store import TravelStore

        calendar, birthdays, todos = ctx.get("calendar"), ctx.get("birthdays"), ctx.get("todos")
        commute = None
        s = ctx.settings
        if s.commute.enabled and s.commute.destination:
            from ..commute.service import CommuteService

            commute = CommuteService(s.commute, ctx.get("driving"), ctx.get("transit"), s.routines.timezone)
        if calendar is None and commute is None and (birthdays is None or todos is None):
            return None
        weather = None
        try:
            from ..wiring.features import _weather_fn

            weather = _weather_fn(s, todos)
        except Exception:  # noqa: BLE001
            log.info("travel auto: weather not available")
        self.svc = TravelAuto(
            cfg,
            TravelStore(ctx.data_dir / "travel_auto.db"),
            calendar=calendar,
            driving=ctx.get("driving"),
            transit=ctx.get("transit"),
            commute=commute,
            todos=todos,
            lists=ctx.get("lists"),
            birthdays=birthdays,
            notes=ctx.get("notes"),
            warnings=ctx.get("warnings"),
            weather=weather,
            memory_search=_memory_search(s.agent.workspace),
        )
        return self.svc

    def started(self, ctx: FeatureContext) -> None:
        agent = ctx.agent
        if self.svc is None or agent is None or not hasattr(agent, "oneshot"):
            return

        async def oneshot(prompt: str, ref: str) -> str:
            return await agent.oneshot(prompt, source="travel", ref=ref, minimal=True) or ""

        self.svc.oneshot = oneshot

    def background(self) -> list[BackgroundTask]:
        return [self.svc.run] if self.svc else []

    async def close(self) -> None:
        if self.svc is not None:
            self.svc.store.close()
