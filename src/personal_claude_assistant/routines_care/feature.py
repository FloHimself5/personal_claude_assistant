"""The routines_care feature: medication/routine reminders with a Taken button (`/meds`; local)."""

from __future__ import annotations

import asyncio
from typing import Any

from ..config import CareConfig
from ..core.feature import BackgroundTask, Feature, FeatureContext, McpServer
from ..core.interfaces import CommandHandler
from ..core.notice import tagged
from .automations import register as register_refill
from .service import CareService
from .store import CareStore


class CareFeature(Feature):
    name = "routines_care"
    config_model = CareConfig
    config_section = "care"
    app_capability = "care"

    def __init__(self) -> None:
        self.svc: CareService | None = None

    def build(self, ctx: FeatureContext, cfg: CareConfig) -> Any:
        self.svc = CareService(
            cfg,
            CareStore(ctx.data_dir / "care.db"),
            tagged(ctx.alert, "nudge", open="today"),
            kitchen=ctx.get("kitchen"),
            todos=ctx.get("todos"),
        )
        register_refill(self.svc)
        return self.svc

    def prompt(self) -> str:
        from .tools import CARE_PROMPT

        return CARE_PROMPT

    def mcp_servers(self) -> dict[str, McpServer]:
        from .tools import create_care_server

        assert self.svc is not None
        return {"care": create_care_server(self.svc)}

    def commands(self) -> dict[str, CommandHandler]:
        assert self.svc is not None
        return {"meds": self.svc.command}

    def background(self) -> list[BackgroundTask]:
        svc = self.svc
        assert svc is not None

        async def run(stop: asyncio.Event) -> None:
            await svc.run(stop)

        return [run]

    async def close(self) -> None:
        if self.svc is not None:
            self.svc.store.close()
