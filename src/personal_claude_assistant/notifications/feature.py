"""Feature: runs the digest release loop and exposes the gate (`morning_info()`) to the briefing."""

from __future__ import annotations

from typing import Any

from ..config import NoticeConfig
from ..core.feature import BackgroundTask, Feature, FeatureContext


class NotificationsFeature(Feature):
    name = "notifications"
    config_model = NoticeConfig
    config_section = "notifications"

    def __init__(self) -> None:
        self.gate: Any = None
        self.notify: Any = None

    def enabled(self, cfg: Any) -> bool:
        return bool(cfg.quiet or cfg.digests)

    def build(self, ctx: FeatureContext, cfg: NoticeConfig) -> Any | None:
        self.notify = ctx.notify
        self.gate = getattr(ctx.notify, "gate", None)
        return self.gate  # the service: `morning_info()` for the briefing's "while you slept" block

    def background(self) -> list[BackgroundTask]:
        gate, notify = self.gate, self.notify
        if gate is None or notify is None:
            return []
        return [lambda stop: gate.run(stop, notify.send)]
