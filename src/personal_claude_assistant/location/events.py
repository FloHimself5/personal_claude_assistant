"""Tiny in-process event bus for zone events (``arrived`` / ``left``) — e.g. smart-home hooks later."""

from __future__ import annotations

import inspect
import logging
from collections.abc import Awaitable, Callable

from .store import ZoneEvent

log = logging.getLogger(__name__)

Listener = Callable[[ZoneEvent], Awaitable[None] | None]


class EventBus:
    def __init__(self) -> None:
        self.listeners: list[Listener] = []

    def subscribe(self, fn: Listener) -> None:
        self.listeners.append(fn)

    async def emit(self, event: ZoneEvent) -> None:
        """Calls every listener; one failing listener never stops the others."""
        for fn in list(self.listeners):
            try:
                res = fn(event)
                if inspect.isawaitable(res):
                    await res
            except Exception:
                log.exception("zone event listener failed (%s %s)", event.kind, event.zone)
