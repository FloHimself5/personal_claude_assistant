"""Watchdog for delegated jobs: reminds about unanswered prompts, cancels stuck and stalled jobs.

Reads the live state (``LiveJobs``: pending interaction, last SDK activity); zero model tokens. Notes go
through the proactive/notify path."""

from __future__ import annotations

import asyncio
import logging
from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

from .live import LiveJob

if TYPE_CHECKING:
    from .manager import JobManager

log = logging.getLogger(__name__)

Note = Callable[[str], Awaitable[None]]
Repost = Callable[[str], Awaitable[str]]
SLEPT_S = 30.0
"""A wait that took this much longer than planned: the machine slept."""


@dataclass
class WatchdogConfig:
    enabled: bool = True
    waiting_remind_min: float = 3
    waiting_cancel_min: float = 30
    stalled_min: float = 10
    interval_s: float = 30


def waits_for(j: LiveJob) -> str:
    p = j.pending
    if p is None:
        return "your answer"
    if p.kind == "approval":
        return f"your approval: {p.tool}"
    return f"your answer: {p.summary[:100]}"


class Watchdog:
    def __init__(
        self, manager: JobManager, cfg: WatchdogConfig, note: Note | None = None, repost: Repost | None = None
    ) -> None:
        self.manager = manager
        self.cfg = cfg
        self.note = note
        self.repost = repost
        self._reminded: set[tuple[str, float]] = set()
        """(job id, waiting since) already reminded about (waits without a pending record)."""
        self._asleep: deque[tuple[float, float]] = deque(maxlen=50)
        """Spans of the wall clock in which nothing ran here: the machine slept, or the clock was set."""

    def _awake_minutes(self, since: float, now: float) -> float:
        """Minutes from `since` to `now` without the time the machine slept: a job cannot work, and nobody
        can answer it, while the server is asleep."""
        slept = sum(max(0.0, min(end, now) - max(start, since)) for start, end in self._asleep)
        return (now - since - slept) / 60

    async def tick(self) -> list[str]:
        """One check; returns what was done (for logs and tests)."""
        live = self.manager.live
        now = live.clock()
        done: list[str] = []
        for j in live.jobs():
            if j.status == "waiting":
                since = j.pending.since if j.pending is not None else j.status_since
                minutes = self._awake_minutes(since, now)
                if minutes > self.cfg.waiting_cancel_min:
                    if await self.manager.cancel(j.id):
                        done.append(f"cancel-waiting {j.id}")
                        await self._note(
                            f"{j.agent} ({j.id}) waited {int(minutes)} min for {waits_for(j)} — cancelled. "
                            "Say 'retry' to rerun."
                        )
                elif minutes > self.cfg.waiting_remind_min and not self._was_reminded(j, since):
                    done.append(f"remind {j.id}")
                    if self.repost is not None:
                        try:
                            await self.repost(j.id)
                        except Exception:
                            log.exception("watchdog: re-posting the prompt of job %s failed", j.id)
                    await self._note(f"{j.agent} ({j.id}) is waiting for {waits_for(j)}")
            elif j.status == "running":
                idle = self._awake_minutes(j.last_activity or j.started, now)
                if idle > self.cfg.stalled_min and await self.manager.cancel(j.id):
                    done.append(f"cancel-stalled {j.id}")
                    await self._note(
                        f"{j.agent} ({j.id}) stalled (no activity for {int(idle)} min), cancelled; "
                        "say 'retry' to rerun."
                    )
        return done

    def _was_reminded(self, j: LiveJob, since: float) -> bool:
        if j.pending is not None:
            if j.pending.reminded:
                return True
            j.pending.reminded = True
            return False
        key = (j.id, since)
        if key in self._reminded:
            return True
        self._reminded.add(key)
        return False

    async def _note(self, text: str) -> None:
        if self.note is None:
            return
        try:
            await self.note(text)
        except Exception:
            log.exception("watchdog: note failed")

    async def run(self, stop: asyncio.Event) -> None:
        clock = self.manager.live.clock
        while not stop.is_set():
            try:
                await self.tick()
            except Exception:
                log.exception("watchdog tick failed")
            before = clock()
            try:
                await asyncio.wait_for(stop.wait(), self.cfg.interval_s)
            except TimeoutError:
                pass
            if (after := clock()) - before > self.cfg.interval_s + SLEPT_S:
                self._asleep.append((before, after))
