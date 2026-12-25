"""Battery warning and the "I was offline" notice. No model, no network of its own."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass
from datetime import datetime, tzinfo
from pathlib import Path

from ..config import PowerConfig
from ..core.notice import t
from ..util import atomic
from .supply import Power, read_power

log = logging.getLogger("assistant")

TICK_SECONDS = 60.0
START_DELAY = 120.0
"""After the start: the channels connect, and a clock that lost its battery is set from the network."""
STEADY = 60.0
"""A low battery and returned power must last this long, so that a loose plug is not a series of notices."""

Say = Callable[[str, bool], Awaitable[None]]
"""(text, urgent) -> post one notice to the admin; raises when no channel took it."""


@dataclass
class BatteryState:
    since: float | None = None
    """On battery since (epoch seconds)."""
    back_since: float | None = None
    warned: bool = False
    low_warned: bool = False


class PowerWatch:
    """One notice on battery, one urgent notice when low, one when power is back. The state is kept in a
    file: a restart during a power cut repeats nothing."""

    def __init__(
        self,
        cfg: PowerConfig,
        path: Path,
        say: Say,
        language: str | None = None,
        read: Callable[[], Power | None] = read_power,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.cfg, self.path, self.say, self.language = cfg, path, say, language
        self.read, self.clock = read, clock
        self.state = self._load()

    def _load(self) -> BatteryState:
        try:
            d = json.loads(self.path.read_text(encoding="utf-8"))
            since, back = d["since"], d["back_since"]
            return BatteryState(
                None if since is None else float(since),
                None if back is None else float(back),
                bool(d["warned"]),
                bool(d["low_warned"]),
            )
        except (OSError, ValueError, TypeError, KeyError):
            return BatteryState()

    def _set(self, new: BatteryState) -> None:
        if new == self.state:
            return
        self.state = new
        try:
            atomic.write_text(self.path, json.dumps(asdict(new)))
        except OSError:
            log.warning("power: state not saved")

    async def tick(self) -> str:
        """One check; returns what was posted: "" | battery | low | back."""
        p = await asyncio.to_thread(self.read)
        if p is None or not p.known:
            return ""
        now, s = self.clock(), self.state
        low = p.percent is not None and p.percent <= self.cfg.low_percent
        if p.on_battery or (p.draining and low):  # low although plugged in: the charger is too weak
            since = now if s.since is None else s.since
            self._set(BatteryState(since, None, s.warned, s.low_warned))
            lasted = now - since
            if low and not s.low_warned and lasted >= STEADY:
                await self.say(t(self.language, "power_low", percent=p.percent), True)
                self._set(BatteryState(since, None, True, True))
                return "low"
            if not s.warned and lasted >= self.cfg.battery_notice_minutes * 60:
                await self.say(self._text("power_battery", p), False)
                self._set(BatteryState(since, None, True, s.low_warned))
                return "battery"
            return ""
        if not s.warned:
            self._set(BatteryState())
            return ""
        back = now if s.back_since is None else s.back_since
        self._set(BatteryState(s.since, back, s.warned, s.low_warned))
        if now - back < STEADY:
            return ""
        await self.say(self._text("power_back", p), False)
        self._set(BatteryState())
        return "back"

    def _text(self, key: str, p: Power) -> str:
        return t(self.language, key, battery="?" if p.percent is None else f"{p.percent}%")

    async def run(self, stop: asyncio.Event, every: float = TICK_SECONDS) -> None:
        while not stop.is_set():
            try:
                await self.tick()
            except Exception as e:  # noqa: BLE001 - tried again at the next tick
                log.warning("power: check or notice failed: %s", type(e).__name__)
            try:
                await asyncio.wait_for(stop.wait(), every)
            except TimeoutError:
                pass


class OutageWatch:
    """Writes "alive" once a minute; after a start it tells how long that was missing."""

    def __init__(
        self,
        cfg: PowerConfig,
        path: Path,
        say: Say,
        language: str | None = None,
        tz: tzinfo | None = None,
        clock: Callable[[], float] = time.time,
        mono: Callable[[], float] = time.monotonic,
    ) -> None:
        self.cfg, self.path, self.say, self.language, self.tz = cfg, path, say, language, tz
        self.clock, self.mono = clock, mono
        self.started = mono()
        self.last_alive = self._load()

    def _load(self) -> float | None:
        try:
            return float(json.loads(self.path.read_text(encoding="utf-8"))["alive"])
        except (OSError, ValueError, TypeError, KeyError):
            return None

    def beat(self) -> None:
        try:
            atomic.write_text(self.path, json.dumps({"alive": self.clock()}))
        except OSError:
            log.warning("power: alive file not written")

    def notice(self) -> str | None:
        """ "I was offline from X to Y", None after an ordinary restart. The start is counted back from now:
        right after a power loss the clock can still be hours behind."""
        if self.last_alive is None or self.cfg.outage_notice_minutes <= 0:
            return None
        start = self.clock() - (self.mono() - self.started)
        if start - self.last_alive <= self.cfg.outage_notice_minutes * 60:
            return None
        a, b = (datetime.fromtimestamp(x, self.tz) for x in (self.last_alive, start))
        fmt = "%H:%M" if a.date() == b.date() else "%d.%m. %H:%M"
        return t(self.language, "power_offline", start=a.strftime(fmt), end=b.strftime(fmt))

    async def run(self, stop: asyncio.Event, delay: float = START_DELAY, every: float = TICK_SECONDS) -> None:
        wait, text, checked = delay, None, False
        while True:
            try:
                await asyncio.wait_for(stop.wait(), wait)
                return
            except TimeoutError:
                wait = every
            if not checked:
                text, checked = self.notice(), True
            self.beat()
            if text is not None:
                try:
                    await self.say(text, False)
                    text = None
                except Exception as e:  # noqa: BLE001 - tried again with the next beat
                    log.warning("power: outage notice failed: %s", type(e).__name__)
