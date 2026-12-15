"""Usage-aware scheduling (automation A32): defer non-urgent background model work while the Claude
5-hour window is nearly used up, so chat keeps the rest.

``UsageGate.read()`` returns ``(percent used, reset epoch)`` of the 5-hour window (wired from the status-line
file + rate-limit events, see autonomy/feature.py). At or above ``threshold`` percent the gate defers:
deferrable work calls ``await usage_gate().wait(label)`` before its model run and sleeps until the window
resets (or usage drops). User requests never ask the gate. Without a reader the gate never defers.

``usage_gate()`` is the process-wide gate (like core/actions.registry())."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable
from typing import Any

log = logging.getLogger(__name__)

Reader = Callable[[], tuple[float | None, float | None]]
"""() -> (5-hour window percent used 0-100, reset time as epoch seconds); None = unknown."""
DEFAULT_THRESHOLD = 90.0
POLL_SECONDS = 60.0
MIN_DELAY = 1.0  # never re-check faster than this, even right at the reset
UNKNOWN_RESET_WAIT = 30 * 60.0
"""Sleep when the reset time is unknown before looking again."""
MAX_WAIT = 6 * 3600.0
"""Never hold work longer than this (a stale reading must not block a job forever)."""


class UsageGate:
    def __init__(
        self,
        read: Reader | None = None,
        threshold: float = DEFAULT_THRESHOLD,
        clock: Callable[[], float] = time.time,
        on_defer: Callable[[str, float | None], Any] | None = None,
    ) -> None:
        self.read = read
        self.threshold = threshold
        self.clock = clock
        self.on_defer = on_defer
        """Called once per deferred label and window: (label, resets_at) — the silent done-log row."""
        self.waiting: dict[str, float | None] = {}
        """Labels waiting right now -> reset epoch."""
        self._noted: set[tuple[str, float | None]] = set()

    def _reading(self) -> tuple[float | None, float | None]:
        if self.read is None:
            return None, None
        try:
            pct, resets = self.read()
        except Exception:
            log.exception("usage gate: cannot read the 5-hour window")
            return None, None
        if resets is not None and resets <= self.clock():
            return None, None  # the window has reset since the reading
        return pct, resets

    def deferring(self) -> bool:
        pct, _ = self._reading()
        return pct is not None and pct >= self.threshold

    def resets_at(self) -> float | None:
        return self._reading()[1]

    def state(self) -> dict[str, Any]:
        """For the feed meta: {percent, threshold, deferring, resets_at, waiting}."""
        pct, resets = self._reading()
        return {
            "percent": None if pct is None else round(pct, 1),
            "threshold": self.threshold,
            "deferring": pct is not None and pct >= self.threshold,
            "resets_at": resets,
            "waiting": sorted(self.waiting),
        }

    async def wait(
        self, label: str, stop: asyncio.Event | None = None, *, poll: float = POLL_SECONDS
    ) -> bool:
        """Sleep while the gate defers (until the reset, re-checking every `poll` s, at most MAX_WAIT).
        Returns True when it waited. Never raises."""
        if not self.deferring():
            return False
        start = self.clock()
        resets = self.resets_at()
        log.info("usage gate: %s deferred until the 5-hour window resets", label)
        mark = (label, resets)
        if mark not in self._noted:
            self._noted.add(mark)
            if self.on_defer is not None:
                try:
                    self.on_defer(label, resets)
                except Exception:
                    log.exception("usage gate: on_defer failed")
        self.waiting[label] = resets
        try:
            while self.deferring() and self.clock() - start < MAX_WAIT:
                if stop is not None and stop.is_set():
                    break
                until = self.resets_at()
                left = (until - self.clock()) if until else UNKNOWN_RESET_WAIT
                delay = max(MIN_DELAY, min(poll, left))
                if stop is not None:
                    try:
                        await asyncio.wait_for(stop.wait(), delay)
                    except TimeoutError:
                        pass
                else:
                    await asyncio.sleep(delay)
        finally:
            self.waiting.pop(label, None)
        log.info("usage gate: %s continues", label)
        return True


_gate: UsageGate | None = None


def usage_gate() -> UsageGate:
    """The process-wide gate (one that never defers until the autonomy feature installs its reader)."""
    global _gate
    if _gate is None:
        _gate = UsageGate()
    return _gate


def set_usage_gate(gate: UsageGate | None) -> None:
    global _gate
    _gate = gate
