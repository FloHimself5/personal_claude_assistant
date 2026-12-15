"""Generic appliance alerts on plug power, edge-triggered like rules.py.

cycle_done: running (power >= start_above_w for start_minutes) then idle (<= done_below_w for
done_minutes) -> one "done" notice. still_on: power >= above_w for `minutes` while everyone is away -> one
ask notice with a switch-off button; re-armed when the load drops or someone is home again."""

from __future__ import annotations

import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from ..config import PlugAlertConfig

log = logging.getLogger(__name__)

TEXTS: dict[str, dict[str, str]] = {
    "en": {
        "done": "{name} is done.",
        "still_on": "{name} is still drawing {w:.0f} W and nobody is home. Switch it off?",
        "off": "Switch off",
        "keep": "Leave on",
        "switched": "{name} switched off.",
        "failed": "Could not switch {name} off: {err}",
    },
    "de": {
        "done": "{name} ist fertig.",
        "still_on": "{name} zieht noch {w:.0f} W und niemand ist zu Hause. Ausschalten?",
        "off": "Ausschalten",
        "keep": "Anlassen",
        "switched": "{name} ausgeschaltet.",
        "failed": "{name} konnte nicht ausgeschaltet werden: {err}",
    },
}

Send = Callable[..., Awaitable[Any]]  # notify.send(text, actions, kind=, tier=)


@dataclass
class _State:
    running: bool = False
    since: float | None = None  # when the pending condition (start or done) began
    latched: bool = False  # still_on: already asked


class PlugAlerts:
    def __init__(
        self,
        alerts: list[PlugAlertConfig],
        send: Send,
        away: Callable[[], bool],
        switch_off: Callable[[str], Awaitable[Any]],
        lang: Callable[[], str] = lambda: "de",
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.alerts = [a for a in alerts if a.enabled]
        self.send, self.away, self.switch_off, self.lang, self.clock = send, away, switch_off, lang, clock
        self._st = [_State() for _ in self.alerts]
        self.fired = 0

    def _t(self, key: str, **kw: Any) -> str:
        table = TEXTS.get(self.lang()) or TEXTS["en"]
        return table[key].format(**kw)

    async def observe(self, status: dict[str, Any]) -> None:
        if not status.get("reachable"):
            return  # an offline plug neither starts nor ends anything
        power = status.get("power_w")
        if power is None:
            return
        for a, st in zip(self.alerts, self._st, strict=True):
            if str(status.get("name", "")).lower() != a.plug.lower():
                continue
            try:
                if a.kind == "cycle_done":
                    await self._cycle(a, st, float(power), status)
                else:
                    await self._still_on(a, st, float(power), status)
            except Exception:
                log.exception("plug alert for %s failed", a.plug)

    def _held(self, st: _State, cond: bool, minutes: float) -> bool:
        """True once `cond` has held for `minutes` without a break."""
        now = self.clock()
        if not cond:
            st.since = None
            return False
        if st.since is None:
            st.since = now
        return now - st.since >= minutes * 60

    async def _cycle(self, a: PlugAlertConfig, st: _State, power: float, status: dict[str, Any]) -> None:
        if not st.running:
            if self._held(st, power >= a.start_above_w, a.start_minutes):
                st.running, st.since = True, None
            return
        if self._held(st, power <= a.done_below_w, a.done_minutes):
            st.running, st.since = False, None
            self.fired += 1
            await self.send(
                self._t("done", name=a.label or status.get("name") or a.plug),
                None,
                kind="report",
                tier="for_you",
            )

    async def _still_on(self, a: PlugAlertConfig, st: _State, power: float, status: dict[str, Any]) -> None:
        hot = power >= a.above_w and self.away()
        if not hot:
            st.since, st.latched = None, False
            return
        if st.latched or not self._held(st, True, a.minutes):
            return
        st.latched = True
        self.fired += 1
        name = a.label or str(status.get("name") or a.plug)
        plug = str(status.get("name") or a.plug)

        async def off() -> None:
            try:
                await self.switch_off(plug)
                await self.send(self._t("switched", name=name), None, kind="report", tier="whenever")
            except Exception as e:  # critical plug, unreachable...
                await self.send(self._t("failed", name=name, err=e), None, kind="report", tier="whenever")

        async def keep() -> None:
            return None

        await self.send(
            self._t("still_on", name=name, w=power),
            {self._t("off"): off, self._t("keep"): keep},
            kind="nudge",
            tier="for_you",
        )
