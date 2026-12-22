"""Household feature: always on, needs no configuration (it only reports on what the other features share)."""

from typing import Annotated, Any

from fastapi import APIRouter, Depends

from ..core.feature import ApiDeps, BackgroundTask, Feature, FeatureContext
from . import privacy
from .live import KITCHEN_AREAS, MEALPLAN_AREAS, US_AREAS, DbWatch, LiveRefresh


class HouseholdFeature(Feature):
    name = "household"
    after = ("kitchen", "mealplan", "us")
    app_capability = "household"

    def __init__(self) -> None:
        self.live: LiveRefresh | None = None
        self.ctx: FeatureContext | None = None
        self.shares: Any = None

    def enabled(self, cfg: Any) -> bool:
        return True

    def build(self, ctx: FeatureContext, cfg: Any) -> Any:
        self.ctx, self.shares = ctx, privacy.share_facts(ctx.settings)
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

    def api_routes(self, router: APIRouter, deps: ApiDeps) -> None:
        Authed = Annotated[Any, Depends(deps.auth)]
        ctx, shares = self.ctx, self.shares
        assert ctx is not None

        @router.get("/household/privacy")
        async def household_privacy(device: Authed, lang: str = "en") -> dict[str, Any]:
            """{partner, admin, you_are_admin, notes, areas: [{key, title, state, others, stored}]}."""
            return privacy.page(privacy.collect(ctx.settings, ctx.get, shares), lang)

    async def close(self) -> None:
        if self.live is not None:
            self.live.close()
