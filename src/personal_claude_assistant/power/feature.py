"""Power and outages: battery warning (Linux), "I was offline" notice after an outage. Admin instance only."""

from __future__ import annotations

from typing import Any

from ..config import PowerConfig
from ..core.feature import BackgroundTask, Feature, FeatureContext
from .service import OutageWatch, PowerWatch, log
from .supply import SYSFS


class PowerFeature(Feature):
    name = "power"
    config_model = PowerConfig
    config_section = "power"

    def __init__(self) -> None:
        self.ctx: FeatureContext | None = None
        self.watch: PowerWatch | None = None
        self.outage: OutageWatch | None = None

    def build(self, ctx: FeatureContext, cfg: PowerConfig) -> Any | None:
        if ctx.settings.instance.role == "user":
            return None  # the machine is the admin's: one notice, not one per instance
        self.ctx = ctx
        lang = ctx.settings.notifications.language
        if SYSFS.is_dir():
            self.watch = PowerWatch(cfg, ctx.data_dir / "power_state.json", self._say, lang)
        self.outage = OutageWatch(cfg, ctx.data_dir / "alive.json", self._say, lang, ctx.tz)
        return self

    async def _say(self, text: str, urgent: bool) -> None:
        notify = self.ctx.notify if self.ctx else None
        if notify is None:
            log.warning("power: %s", text)
            return
        await notify.send(
            text,
            None,
            kind="safety" if urgent else "report",  # only safety passes quiet hours
            tier=None if urgent else "for_you",
            open="chat",
            audience="system",
            must_deliver=True,
        )

    def background(self) -> list[BackgroundTask]:
        return [w.run for w in (self.watch, self.outage) if w is not None]
