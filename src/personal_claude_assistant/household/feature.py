"""Household feature: always on, needs no configuration (it only reports on what the other features share)."""

from typing import Any

from ..core.feature import BackgroundTask, Feature, FeatureContext
from .live import KITCHEN_AREAS, MEALPLAN_AREAS, US_AREAS, DbWatch, LiveRefresh


class HouseholdFeature(Feature):
    name = "household"
    after = ("kitchen", "mealplan", "us")

    def __init__(self) -> None:
        self.live: LiveRefresh | None = None

    def enabled(self, cfg: Any) -> bool:
        return True

    def build(self, ctx: FeatureContext, cfg: Any) -> Any:
        watches = []
        if ctx.get("kitchen") is not None:
            watches.append(DbWatch(ctx.settings.kitchen.db, KITCHEN_AREAS))
        if (plan := ctx.get("mealplan")) is not None:
            watches.append(DbWatch(plan.store.path, MEALPLAN_AREAS))
        if (us := ctx.get("us")) is not None:
            watches.append(DbWatch(us.store.path, US_AREAS))
        channels = ctx.channels
        self.live = LiveRefresh(watches, lambda: channels.get("app"))
        return self

    def background(self) -> list[BackgroundTask]:
        return [self.live.run] if self.live is not None and self.live.watches else []

    async def close(self) -> None:
        if self.live is not None:
            self.live.close()
