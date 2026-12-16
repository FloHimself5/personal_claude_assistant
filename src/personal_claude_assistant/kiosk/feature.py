"""Kiosk wake word as a Feature: the listener runs only when `kiosk.wake_word.enabled` and the host can."""

from __future__ import annotations

import logging
from typing import Any

from ..core.feature import BackgroundTask, Feature, FeatureContext
from .wake import EVENT, WakeListener, unavailable_reason

log = logging.getLogger(__name__)


class KioskWakeFeature(Feature):
    name = "kiosk_wake"
    config_section = "kiosk"

    def __init__(self) -> None:
        self.listener: WakeListener | None = None
        self.channels: dict[str, Any] = {}

    def enabled(self, cfg: Any) -> bool:
        return bool(cfg.wake_word.enabled)

    def build(self, ctx: FeatureContext, cfg: Any) -> Any | None:
        wake = cfg.wake_word
        if (why := unavailable_reason(wake)) is not None:
            log.info("kiosk wake word is off: %s", why)
            return None
        self.channels = ctx.channels
        self.listener = WakeListener(wake, self._emit)
        return self.listener

    def _emit(self, score: float, at: str) -> None:
        app = self.channels.get("app")
        if app is not None and hasattr(app, "broadcast_kiosk"):
            app.broadcast_kiosk(EVENT, {"score": score, "at": at})

    def background(self) -> list[BackgroundTask]:
        return [self.listener.run] if self.listener else []
