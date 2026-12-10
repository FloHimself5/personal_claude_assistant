"""Periodic connectivity watchdog: Tailscale (repair + transition notes) and location freshness reminders."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections.abc import Awaitable, Callable
from datetime import datetime, tzinfo
from typing import Any

from ..config import ConnectivityConfig
from .phone import STALE_STEPS
from .tailscale import Tailscale, TsStatus

log = logging.getLogger(__name__)

TS_KEY = "connectivity:tailscale"  # "up" | "down" | "tailnet" (logged into the wrong tailnet)
LOC_KEY = "connectivity:location_reminded"  # epoch seconds of the last reminder


def _age(seconds: float) -> str:
    return f"{seconds / 3600:.0f} h" if seconds < 172800 else f"{seconds / 86400:.0f} days"


class ConnectivityService:
    def __init__(
        self,
        cfg: ConnectivityConfig,
        tailscale: Tailscale | None,
        kv: Any,  # board.store.KvStore (get/set)
        send: Callable[[str], Awaitable[None]] | None,
        location: Any = None,  # location.service.LocationService (current(), is_paused()) or None
        tz: tzinfo | None = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.cfg, self.tailscale, self.kv, self.send = cfg, tailscale, kv, send
        self.location, self.tz, self.clock = location, tz, clock

    async def _post(self, text: str) -> None:
        if self.send is None:
            return
        try:
            await self.send(text)
        except Exception:
            log.exception("could not post connectivity note")

    # --- Tailscale ------------------------------------------------------------------------------

    async def check_tailscale(self) -> TsStatus | None:
        """Ensure/repair; posts only on transitions (down → up, up → down after a failed repair)."""
        if self.tailscale is None:
            return None
        st = await self.tailscale.ensure()
        if not st.supported:
            return st
        if st.repaired:
            log.info("tailscale repaired: %s", ", ".join(st.repaired))
        new = "up" if st.ok else ("tailnet" if st.wrong_tailnet else "down")
        old = self.kv.get(TS_KEY)
        if new != old:
            log.info("tailscale %s → %s (%s)", old or "unknown", new, st.detail)
            self.kv.set(TS_KEY, new)
            if new == "up" and old in ("down", "tailnet"):
                await self._post("✓ Tailscale back — dashboard and OwnTracks reachable again.")
            elif new == "tailnet":
                await self._post(
                    f"⚠️ {st.detail}. The phone can't reach the dashboard / OwnTracks endpoint — switch the "
                    "Tailscale account back on the Mac (menu bar → Tailscale → account). No serve repair "
                    "is attempted meanwhile."
                )
            elif new == "down":
                await self._post(
                    f"⚠️ Tailscale down: {st.detail} (repair failed). The phone can't reach the "
                    "dashboard / OwnTracks endpoint — check the Tailscale app on the Mac."
                )
        return st

    # --- location freshness ---------------------------------------------------------------------

    def location_age(self, now: float | None = None) -> float | None:
        """Seconds since the last stored point; None when location is off/paused; inf when no point."""
        loc = self.location
        if loc is None or (hasattr(loc, "is_paused") and loc.is_paused()):
            return None
        p = loc.current()
        return float("inf") if p is None else max(0.0, (now or self.clock()) - p.ts)

    def _waking(self, now: datetime) -> bool:
        return self.cfg.waking_start_hour <= now.hour < self.cfg.waking_end_hour

    async def check_location(self, now: float | None = None) -> bool:
        """Posts one reminder when the last point is stale during waking hours (≤ 1 per repeat_hours)."""
        now = now if now is not None else self.clock()
        age = self.location_age(now)
        if age is None or age < self.cfg.location_stale_hours * 3600:
            return False
        if not self._waking(datetime.fromtimestamp(now, self.tz)):
            return False
        try:
            last = float(self.kv.get(LOC_KEY) or 0)
        except ValueError:
            last = 0.0
        if now - last < self.cfg.location_repeat_hours * 3600:
            return False
        self.kv.set(LOC_KEY, str(now))
        when = "no point stored" if age == float("inf") else f"last point {_age(age)} ago"
        log.info("location stale (%s): reminding", when)
        await self._post(f"📍 No phone location for a while ({when}). On the Android phone:\n{STALE_STEPS}")
        return True

    # --- loop -----------------------------------------------------------------------------------

    async def tick(self) -> None:
        for step in (self.check_tailscale, self.check_location):
            try:
                await step()
            except Exception:
                log.exception("connectivity check %s failed", step.__name__)

    async def run(self, stop: asyncio.Event) -> None:
        while not stop.is_set():
            await self.tick()
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(stop.wait(), self.cfg.check_minutes * 60)
