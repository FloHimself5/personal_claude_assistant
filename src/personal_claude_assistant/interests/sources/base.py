"""The source plugin interface and the poller (per-source interval, exponential backoff on errors).

A source turns one interest into events, with zero tokens: it calls a free public API with the interest's
public name or id only. To add one, write a class with these members and pass it to the service
(`InterestsFeature.sources()` builds the list):

    class ShowSource:
        name = "tvmaze"                  # key in Interest.source_ids and in "why"
        kinds = ("show",)                # interest kinds it serves
        interval = 6 * 3600.0            # seconds between polls (per source)

        async def poll(self, interest: Interest, now: datetime) -> list[Event]:
            ...                          # Event(interest.id, "episode", title, ts, ext_id, self.name, url)

`poll` may raise: the poller logs it and backs off (interval x 2^failures, at most a day)."""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol, runtime_checkable

from ..model import Event, Interest

log = logging.getLogger("assistant")

MAX_BACKOFF = 86400.0


@runtime_checkable
class Source(Protocol):
    name: str
    kinds: tuple[str, ...]
    interval: float

    async def poll(self, interest: Interest, now: datetime) -> list[Event]: ...


@dataclass
class _State:
    next_due: float = 0.0
    failures: int = 0
    last_error: str = ""


class Poller:
    """Decides which source is due and runs it over its interests; one failing source never stops another."""

    def __init__(self, sources: list[Source], clock: Callable[[], float] = time.time) -> None:
        self.sources = list(sources)
        self.clock = clock
        self.state: dict[str, _State] = {s.name: _State() for s in self.sources}

    def for_kind(self, kind: str) -> list[Source]:
        return [s for s in self.sources if kind in s.kinds]

    def due(self) -> list[Source]:
        now = self.clock()
        return [s for s in self.sources if self.state[s.name].next_due <= now]

    async def run(self, interests: list[Interest], now: datetime, force: bool = False) -> list[Event]:
        """Poll every due source (all with `force`) over the interests of its kinds."""
        out: list[Event] = []
        for src in self.sources if force else self.due():
            mine = [i for i in interests if i.kind in src.kinds]
            st = self.state[src.name]
            if not mine:
                st.next_due = self.clock() + src.interval
                continue
            error = ""
            for it in mine:
                try:
                    out += await src.poll(it, now)
                except Exception as e:  # network, API change: keep the others, back off
                    error = type(e).__name__
            if error:
                st.failures += 1
                st.last_error = error
                st.next_due = self.clock() + min(src.interval * 2**st.failures, MAX_BACKOFF)
                log.warning("interests: source %s failed (%s), retry later", src.name, error)
                continue
            st.failures, st.last_error = 0, ""
            st.next_due = self.clock() + src.interval
        return out
