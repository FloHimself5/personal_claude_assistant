"""Zone events (``arrived`` / ``left``) on the core event bus (core/events.py).

The location service keeps its own bus for its listeners (the log line, hooks); every event is also
forwarded to the process-wide bus, where automations subscribe with ``bus().subscribe(ZoneEvent, fn)``."""

from __future__ import annotations

from collections.abc import Awaitable, Callable

from ..core import events as core_events
from .store import ZoneEvent

Listener = Callable[[ZoneEvent], Awaitable[None] | None]


class EventBus(core_events.EventBus):
    def __init__(self, forward: bool = True) -> None:
        super().__init__()
        self.forward = forward

    def subscribe(self, fn: Listener, key: type | str = ZoneEvent) -> core_events.Unsubscribe:  # type: ignore[override]
        return super().subscribe(key, fn)

    async def emit(self, event: ZoneEvent) -> None:
        """Calls every listener (one failing listener never stops the others), then the core bus."""
        await self.publish(event)
        if self.forward:
            await core_events.bus().publish(event)
