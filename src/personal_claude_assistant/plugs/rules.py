"""Plug rules: a plug's power tells whether its device is on; edges switch Hue lights (never re-sent)."""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Protocol

from ..config import PlugRuleConfig

log = logging.getLogger(__name__)


class LightSetter(Protocol):
    async def set(self, target: str, on: bool | None = None) -> str: ...


@dataclass
class _State:
    device_on: bool | None = None  # None until the first clear reading
    pending: bool | None = None  # candidate state waiting out its delay
    since: float = 0.0
    paused_until: float = 0.0


def classify(cfg: PlugRuleConfig, s: dict[str, Any]) -> bool | None:
    """True = device on, False = device off, None = unknown (unreachable or inside the hysteresis band)."""
    if not s.get("reachable"):
        return None
    if s.get("on") is False:
        return False
    p = s.get("power_w")
    if p is None:
        return None
    if p >= cfg.on_above_w:
        return True
    if p <= cfg.off_below_w:
        return False
    return None


class PlugRules:
    def __init__(
        self,
        rules: list[PlugRuleConfig],
        home: LightSetter | None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.rules = rules
        self.home = home
        self.clock = clock
        self._st = [_State() for _ in rules]
        self.triggers = 0  # light switches attempted (push latency logging)

    def find(self, key: str) -> int | None:
        k = key.strip().lower()
        for i, r in enumerate(self.rules):
            if k and k in (r.lights.lower(), r.plug.lower(), str(i + 1)):
                return i
        for i, r in enumerate(self.rules):
            if k and (k in r.lights.lower() or k in r.plug.lower()):
                return i
        return None

    def pause(self, key: str, seconds: float) -> str:
        i = self.find(key)
        if i is None:
            return f"unknown rule '{key}' (known: {', '.join(r.lights for r in self.rules) or 'none'})"
        self._st[i].paused_until = self.clock() + seconds if seconds > 0 else 0.0
        r = self.rules[i]
        what = f"paused for {seconds / 3600:.1f} h" if seconds > 0 else "resumed"
        return f"rule {r.plug} -> {r.lights} {what}"

    def lines(self) -> list[str]:
        out = []
        now = self.clock()
        for r, st in zip(self.rules, self._st, strict=True):
            state = {None: "unknown", True: "on", False: "off"}[st.device_on]
            flags = "" if r.enabled else ", disabled"
            if st.paused_until > now:
                flags += f", paused {(st.paused_until - now) / 60:.0f} min more"
            out.append(
                f"{r.plug} -> {r.lights}: device {state} (on >= {r.on_above_w:g} W,"
                f" off <= {r.off_below_w:g} W, off delay {r.off_delay_seconds:g} s){flags}"
            )
        return out

    async def observe(self, status: dict[str, Any]) -> None:
        for i, r in enumerate(self.rules):
            if r.enabled and str(status.get("name", "")).lower() == r.plug.lower():
                await self._step(i, r, self._st[i], classify(r, status))

    async def _step(self, i: int, r: PlugRuleConfig, st: _State, seen: bool | None) -> None:
        now = self.clock()
        if seen is None or seen == st.device_on:
            st.pending = None  # unreachable / band / no change: nothing is waiting any more
            return
        if st.device_on is None:  # first clear reading: initialise, do not act
            st.device_on = seen
            return
        if st.pending != seen:
            st.pending, st.since = seen, now
        if now - st.since < (r.on_delay_seconds if seen else r.off_delay_seconds):
            return
        st.device_on, st.pending = seen, None
        if st.paused_until > now or self.home is None:
            return
        self.triggers += 1
        word = "on" if seen else "off"
        log.info("plug rule #%d: device %s -> lights %s", i + 1, word, word)
        try:
            await self.home.set(r.lights, on=seen)
        except Exception:
            log.exception("plug rule #%d: light switch failed", i + 1)
