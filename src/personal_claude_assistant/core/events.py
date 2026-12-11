"""A small in-process event bus: features publish typed events, automations subscribe to them.

An event is any object (usually a frozen dataclass such as ``location.store.ZoneEvent``). Subscribers pick
events by type (``isinstance``, so subscribing to a base class or ``object`` gets more) or by topic string
(``event.topic`` when the class has one, else the class name; ``"*"`` = everything).

    bus().subscribe(ZoneEvent, on_zone)          # sync or async listener
    await bus().publish(ZoneEvent(ts, "arrived", "home"))

One failing listener never stops the others (it is logged). ``publish_nowait`` schedules a publish from
sync code inside the loop; ``publish_threadsafe`` from another thread. ``bus()`` is the process-wide bus;
tests use ``EventBus()`` directly or ``reset_bus()``."""

from __future__ import annotations

import asyncio
import inspect
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

log = logging.getLogger(__name__)

Listener = Callable[[Any], Awaitable[None] | None]
Unsubscribe = Callable[[], None]


def topic_of(event: Any) -> str:
    """``event.topic`` when set, else the class name."""
    return str(getattr(event, "topic", "") or type(event).__name__)


@dataclass(frozen=True)
class _Sub:
    key: type | str
    fn: Listener

    def matches(self, event: Any) -> bool:
        if isinstance(self.key, str):
            return self.key == "*" or self.key == topic_of(event)
        return isinstance(event, self.key)


class EventBus:
    def __init__(self) -> None:
        self._subs: list[_Sub] = []
        self._pending: set[asyncio.Task[int]] = set()

    def subscribe(self, key: type | str, fn: Listener) -> Unsubscribe:
        """Call `fn(event)` for every event of type `key` (or with topic `key`); returns an unsubscribe."""
        sub = _Sub(key, fn)
        self._subs.append(sub)

        def unsubscribe() -> None:
            if sub in self._subs:
                self._subs.remove(sub)

        return unsubscribe

    def listeners(self, event: Any) -> list[Listener]:
        return [s.fn for s in list(self._subs) if s.matches(event)]

    async def publish(self, event: Any) -> int:
        """Call every matching listener in subscription order; returns how many ran without error."""
        ok = 0
        for fn in self.listeners(event):
            try:
                res = fn(event)
                if inspect.isawaitable(res):
                    await res
                ok += 1
            except Exception:
                log.exception("event listener failed (%s)", topic_of(event))
        return ok

    def publish_nowait(self, event: Any) -> asyncio.Task[int]:
        """Publish from sync code running in the event loop (the task is kept until it is done)."""
        task = asyncio.get_running_loop().create_task(self.publish(event))
        self._pending.add(task)
        task.add_done_callback(self._pending.discard)
        return task

    def publish_threadsafe(self, event: Any, loop: asyncio.AbstractEventLoop) -> Any:
        """Publish from another thread into `loop`; returns a concurrent future."""
        return asyncio.run_coroutine_threadsafe(self.publish(event), loop)

    def clear(self) -> None:
        self._subs.clear()


TOPICS: dict[str, str] = {
    "us.presence_changed": (
        "us/presence.PresenceChanged: a member's coarse presence changed (person, state home|away|on_the_way|"
        "paused|unknown, eta_min, mine). No coordinates or place names."
    ),
}
"""Known publishable topics (name -> what the event carries), for automations to pick from."""


def register_topic(name: str, doc: str) -> None:
    """Add a publishable topic to `TOPICS` (features call this for their own events)."""
    TOPICS.setdefault(name, doc)


_bus: EventBus | None = None


def bus() -> EventBus:
    """The process-wide bus."""
    global _bus
    if _bus is None:
        _bus = EventBus()
    return _bus


def reset_bus() -> EventBus:
    """A fresh process-wide bus (tests)."""
    global _bus
    _bus = EventBus()
    return _bus
