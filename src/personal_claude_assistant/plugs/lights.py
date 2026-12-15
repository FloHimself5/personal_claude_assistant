"""Plugs flagged `light: true` (a lamp or decoration) count as lights for "all lights" commands.

Registered on the smarthome service (`HomeService.light_plugs`) by the plugs feature; critical plugs are
never switched this way.
"""

from __future__ import annotations

import time
from typing import Any

from .service import PlugService

STATE_TTL = 15.0
"""Seconds a read state is reused for GET /home (the plugs are not polled on every request)."""


class LightPlugs:
    def __init__(self, svc: PlugService) -> None:
        self.svc = svc
        self._seen: dict[str, tuple[float, bool]] = {}

    def devices(self) -> list[Any]:
        return [d for d in self.svc.devices.values() if d.light and not d.critical]

    async def switch(self, on: bool) -> tuple[list[str], list[str]]:
        """(switched, failed) plug names; an unreachable plug never raises."""
        done: list[str] = []
        failed: list[str] = []
        for d in self.devices():
            try:
                r = await self.svc.set(d.name, on)
            except Exception:
                failed.append(d.name)
                continue
            done.append(d.name)
            if r.get("on") is not None:
                self._seen[d.name] = (time.monotonic(), bool(r["on"]))
        return done, failed

    async def states(self) -> list[dict[str, Any]]:
        """Every light plug with its last known state (re-read when older than STATE_TTL)."""
        out: list[dict[str, Any]] = []
        for d in self.svc.devices.values():
            if not d.light:
                continue
            seen = self._seen.get(d.name)
            if seen is None or time.monotonic() - seen[0] > STATE_TTL:
                try:
                    r = await self.svc.status(d.name)
                except Exception:
                    r = {}
                if r.get("on") is not None:
                    seen = self._seen[d.name] = (time.monotonic(), bool(r["on"]))
            out.append({"name": d.name, "on": bool(seen[1]) if seen else False, "kind": "plug"})
        return out
