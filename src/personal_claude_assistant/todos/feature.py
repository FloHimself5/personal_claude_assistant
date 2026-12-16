"""Todo upkeep: archives done todos after 7 days and expires stale automation-created ones (no deletes)."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from ..core.feature import BackgroundTask, Feature, FeatureContext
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
