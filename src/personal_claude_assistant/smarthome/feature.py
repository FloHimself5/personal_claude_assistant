"""SmarthomeAutoFeature: lights on when you arrive home after dark, off when everyone has left
(smarthome/automations.py). Needs smarthome, location and (for the partner check) us presence."""

from __future__ import annotations

import logging
from typing import Any

from ..config import SmarthomeConfig
from ..core.feature import Feature, FeatureContext

log = logging.getLogger(__name__)


class SmarthomeAutoFeature(Feature):
    name = "smarthome_auto"
    config_model = SmarthomeConfig
    config_section = "smarthome"
    after = ("us",)

    def __init__(self) -> None:
        self.svc: Any = None
        self._unsub: Any = None

    def enabled(self, cfg: Any) -> bool:
        return bool(cfg.enabled and cfg.auto.enabled)

    def build(self, ctx: FeatureContext, cfg: SmarthomeConfig) -> Any | None:
        home, location = ctx.get("smarthome"), ctx.get("location")
        if home is None or location is None:
            return None
        from ..core import events as core_events
        from ..location.store import ZoneEvent
        from .automations import HomeLights

        us = ctx.get("us")
        inst = ctx.settings.instance
        self.svc = HomeLights(
            home,
            cfg.auto,
            location,
            lambda: getattr(us, "presence", None),
            ctx.tz,
            cfg.hue.credentials.parent / "auto-claims.json",
            is_admin=inst.role == "admin",
        )
        self.svc.register()
        self._unsub = core_events.bus().subscribe(ZoneEvent, self.svc.on_zone)
        return self.svc
