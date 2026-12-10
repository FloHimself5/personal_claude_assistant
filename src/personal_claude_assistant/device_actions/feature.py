"""The device_actions feature: `set_timer` / `set_alarm` / `suggest_wake_alarm` tools; the phone app runs the
`action` card they post (core/device_actions.py)."""

from __future__ import annotations

import logging
from datetime import date, datetime, timedelta
from typing import Any

from ..config import DeviceActionsConfig
from ..core.feature import ChatRef, Feature, FeatureContext, McpServer

log = logging.getLogger("assistant")


class DeviceActionsFeature(Feature):
    name = "device_actions"
    config_model = DeviceActionsConfig
    config_section = "device_actions"
    app_capability = "device_actions"
    after = ("calendar",)

    def __init__(self) -> None:
        self.channels: dict[str, Any] = {}
        self.calendar: Any = None

    def build(self, ctx: FeatureContext, cfg: DeviceActionsConfig) -> Any:
        self.channels = ctx.channels
        self.calendar = ctx.get("calendar")
        return cfg

    async def first_event(self, day: date) -> datetime | None:
        """Start of `day`'s first timed event, None when none (or no calendar)."""
        cal = self.calendar
        if cal is None:
            return None
        start = datetime(day.year, day.month, day.day, tzinfo=cal.tz)
        events = await cal.events(start, start + timedelta(days=1))
        timed = [e.start for e in events if isinstance(e.start, datetime) and e.start >= start]
        return min(timed) if timed else None

    def prompt(self) -> str:
        from .tools import DEVICE_PROMPT

        return DEVICE_PROMPT

    def turn_servers(self, chat: ChatRef) -> dict[str, McpServer]:
        from .tools import create_device_server

        if chat.channel != "app":
            return {}
        server, names = create_device_server(
            self.channels.get(chat.channel), chat.chat_id, self.first_event if self.calendar else None
        )
        return {"device": (server, names)}
