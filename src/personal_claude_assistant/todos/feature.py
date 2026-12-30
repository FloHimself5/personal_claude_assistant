"""Todo upkeep: archives done todos after 7 days and expires stale automation-created ones (no deletes).
Also gives kiosk sessions their own to-do tool (`kiosk_tool`)."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from ..core.feature import BackgroundTask, ChatRef, Feature, FeatureContext, McpServer
from ..core.kiosk import is_kiosk_session
from .store import TodoStore

log = logging.getLogger("assistant")

INTERVAL_S = 6 * 3600
FIRST_RUN_S = 120


class TodosUpkeepFeature(Feature):
    name = "todos_upkeep"
    after = ("todos",)

    def __init__(self) -> None:
        self.store: TodoStore | None = None

    def enabled(self, cfg: Any) -> bool:
        return True

    def build(self, ctx: FeatureContext, cfg: Any) -> Any | None:
        self.store = ctx.get("todos")
        return self.store

    def turn_servers(self, chat: ChatRef) -> dict[str, McpServer]:
        """A kiosk session gets a to-do tool that knows only what its screen shows."""
        if self.store is None or not is_kiosk_session(chat.key):
            return {}
        from .kiosk_tool import create_kiosk_todo_server

        return {"kiosk_todos": create_kiosk_todo_server(self.store)}

    def sweep(self) -> dict[str, int]:
        if self.store is None:
            return {}
        counts = self.store.expire_stale()
        if any(counts.values()):
            log.info("todos: upkeep %s", counts)
        return counts

    async def run(self, stop: asyncio.Event) -> None:
        delay = FIRST_RUN_S
        while not stop.is_set():
            try:
                await asyncio.wait_for(stop.wait(), timeout=delay)
            except TimeoutError:
                pass
            if stop.is_set():
                break
            try:
                self.sweep()
            except Exception:
                log.exception("todos: upkeep failed")
            delay = INTERVAL_S

    def background(self) -> list[BackgroundTask]:
        return [self.run] if self.store is not None else []
