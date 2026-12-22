"""The birthdays feature: contacts birthdays, gift ideas, reminders (7 days ahead and on the day)."""

from __future__ import annotations

import logging
from datetime import date, datetime
from typing import Any

from ..config import BirthdaysConfig
from ..core.feature import BackgroundTask, Feature, FeatureContext, McpServer
from ..core.interfaces import CommandHandler

log = logging.getLogger("assistant")


class BirthdaysFeature(Feature):
    name = "birthdays"
    config_model = BirthdaysConfig
    config_section = "birthdays"
    after = ("connections",)

    def __init__(self) -> None:
        self.svc: Any = None

    def build(self, ctx: FeatureContext, cfg: BirthdaysConfig) -> Any:
        from .service import BirthdayService
        from .store import BirthdayStore

        connections, notify = ctx.get("connections"), ctx.notify
        if connections is None or notify is None:
            return None

        async def post(text: str, when: str, title: str) -> None:
            # a nudge (digest-able); on the day it is "for you". Quiet hours apply in the notice gate.
            await notify.send(
                text,
                None,
                kind="nudge",
                tier="for_you" if when == "today" else None,
                open="chat",
                title=title,
                must_deliver=True,
            )

        self.svc = BirthdayService(
            BirthdayStore(ctx.data_dir / "birthdays.db"),
            connections,
            post,
            lead_days=cfg.lead_days,
            hour=cfg.hour,
            sync_hours=cfg.sync_hours,
        )
        return self.svc

    def started(self, ctx: FeatureContext) -> None:
        us = ctx.get("us")
        if self.svc is not None and us is not None and hasattr(us, "gift_ideas_for"):
            self.svc.interest_ideas = us.gift_ideas_for

    def prompt(self) -> str:
        from .tools import PROMPT

        return PROMPT

    def mcp_servers(self) -> dict[str, McpServer]:
        from .tools import create_birthdays_server

        return {"birthdays": create_birthdays_server(self.svc)} if self.svc else {}

    def commands(self) -> dict[str, CommandHandler]:
        from .commands import birthdays_command, gift_command, gifts_command

        if not self.svc:
            return {}
        return {
            "birthdays": birthdays_command(self.svc),
            "gift": gift_command(self.svc),
            "gifts": gifts_command(self.svc),
        }

    def background(self) -> list[BackgroundTask]:
        return [self.svc.run] if self.svc else []

    def today_items(self, now: datetime) -> list[dict[str, Any]]:
        if self.svc is None:
            return []
        return [
            {"time": None, "kind": "birthday", "title": f"🎂 {p['name']}{self.svc.age_text(p, on)}",
             "detail": "birthday today", "done": False}
            for p, on, _ in self.svc.upcoming(0, now.date())
        ]  # fmt: skip

    def week_items(self, start: date, days: int) -> list[dict[str, Any]]:
        if self.svc is None or days <= 0:
            return []
        return [
            {"date": on.isoformat(), "time": None, "kind": "birthday",
             "title": f"🎂 {p['name']}{self.svc.age_text(p, on)}", "detail": "birthday"}
            for p, on, _ in self.svc.upcoming(days - 1, start)
        ]  # fmt: skip
