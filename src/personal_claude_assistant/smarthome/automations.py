# ruff: noqa: E501
"""Lights that follow you home, on the autonomy framework (core/autonomy.py): local, no model tokens.

- ``smarthome.arrive_lights_on`` (default "tell"): your phone enters the home zone between sunset (computed
  from the saved home coordinates, no network) and ``dark_until_hour``: configured scene/rooms on. Skipped when
  those lights are already on or the partner's shared presence says "home". Undo restores on/off + brightness.
- ``smarthome.leave_lights_off`` (default "tell"): you leave the home zone and the partner's shared presence
  (state word only) is not "home" (unknown counts as away only with ``unknown_is_away``): lights off. Undo
  restores the previous state.

One actor: ``only_admin`` limits it to the admin instance; otherwise every instance acts for its own person and a
claim file next to the shared Hue credentials makes sure one real-world event switches the lights once."""

from __future__ import annotations

import json
import logging
import os
import time
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any

from ..core.autonomy import ActionKind, register_kind
from ..core.autonomy_service import autonomy
from ..location.store import ZoneEvent
from .sun import is_dark_window

log = logging.getLogger("assistant")

ON_KIND = "smarthome.arrive_lights_on"
OFF_KIND = "smarthome.leave_lights_off"
CLAIM_SECONDS = 300.0


def claim(path: Path, kind: str, window: float = CLAIM_SECONDS, now: float | None = None) -> bool:
    """True when this process may act: nobody claimed `kind` within `window` seconds (atomic across processes)."""
    from ..util.filelock import try_lock, unlock

    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path.with_suffix(".lock"), os.O_RDWR | os.O_CREAT, 0o600)
    try:
        for _ in range(50):
            if try_lock(fd):
                break
            time.sleep(0.02)
        else:
            return False
        try:
            data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        except (OSError, ValueError):
            data = {}
        t = time.time() if now is None else now
        if t - float(data.get(kind, 0) or 0) < window:
            return False
        data[kind] = t
        path.write_text(json.dumps(data), encoding="utf-8")
        return True
    finally:
        unlock(fd)
        os.close(fd)


class HomeLights:
    def __init__(
        self,
        home: Any,
        cfg: Any,
        location: Any,
        presence: Callable[[], Any],
        tz: Any,
        claim_path: Path | None = None,
        is_admin: bool = True,
        now: Callable[[], datetime] | None = None,
    ) -> None:
        self.home, self.cfg, self.location, self.presence = home, cfg, location, presence
        self.tz, self.claim_path, self.is_admin = tz, claim_path, is_admin
        self._now = now

    def now(self) -> datetime:
        return self._now() if self._now else datetime.now(self.tz).astimezone(self.tz)

    # -- kinds -----------------------------------------------------------------------------------
    def register(self) -> None:
        register_kind(
            ActionKind(
                ON_KIND,
                reversible=True,
                max_level="silent",
                default_level="tell",
                title="Lights on when you arrive home after dark",
            ),
            do=self._do_on,
            undo=self._undo,
        )
        register_kind(
            ActionKind(
                OFF_KIND,
                reversible=True,
                max_level="silent",
                default_level="tell",
                title="Lights off when everyone has left",
            ),
            do=self._do_off,
            undo=self._undo,
        )

    async def _do_on(self, p: dict[str, Any]) -> dict[str, Any]:
        rooms = list(self.cfg.arrive_rooms)
        before = await self.home.light_state(rooms)
        if self.cfg.arrive_scene:
            msg = await self.home.scene(self.cfg.arrive_scene, rooms[0] if rooms else None)
            if not msg.endswith("on."):
                raise RuntimeError(msg)
        else:
            for r in rooms:
                await self.home.set(r, on=True)
        return {"undo": {"state": before}}

    async def _do_off(self, p: dict[str, Any]) -> dict[str, Any]:
        rooms = list(self.cfg.leave_rooms)
        before = await self.home.light_state(rooms)
        if rooms:
            for r in rooms:
                await self.home.set(r, on=False)
        else:
            await self.home.set("all", on=False)
        return {"undo": {"state": before}}

    async def _undo(self, p: dict[str, Any]) -> None:
        await self.home.restore_lights(p.get("state") or {})

    # -- triggers --------------------------------------------------------------------------------
    async def on_zone(self, e: ZoneEvent) -> None:
        if e.zone.lower() != "home" or e.kind not in ("arrived", "left"):
            return
        try:
            if e.kind == "arrived":
                await self.arrived()
            else:
                await self.left()
        except Exception:
            log.exception("smarthome: lights automation failed")

    def partner_state(self) -> str:
        """The partner's shared state word: home | away | on_the_way | paused | unknown."""
        pres = self.presence()
        if pres is None or not getattr(pres, "partner", None):
            return "unknown"
        return str(pres.view().get("state") or "unknown")

    def _may_act(self) -> bool:
        return self.is_admin or not self.cfg.only_admin

    def _claimed(self, kind: str) -> bool:
        return self.claim_path is None or claim(self.claim_path, kind)

    async def arrived(self) -> str:
        """Returns what happened ("" = nothing): done | pending | skipped reason."""
        auto = autonomy()
        if not self.cfg.arrive_on or auto is None or not self._may_act():
            return ""
        if not (self.cfg.arrive_scene or self.cfg.arrive_rooms):
            return ""
        if not auto.policy.decide(ON_KIND).allowed:
            return ""
        pos = self.location.home_position() if self.location is not None else None
        if pos is None or not is_dark_window(self.now(), pos[0], pos[1], self.cfg.dark_until_hour):
            return ""
        if self.partner_state() == "home":
            return ""  # someone is home already
        if any(s["on"] for s in (await self.home.light_state(list(self.cfg.arrive_rooms))).values()):
            return ""  # already lit
        if not self._claimed(ON_KIND):
            return ""
        out = await auto.propose(ON_KIND, {}, title="You are home after dark: lights on", source="smarthome")
        return out.state

    async def left(self) -> str:
        auto = autonomy()
        if not self.cfg.leave_off or auto is None or not self._may_act():
            return ""
        if not auto.policy.decide(OFF_KIND).allowed:
            return ""
        state = self.partner_state()
        if state == "home" or (state in ("unknown", "paused") and not self.cfg.unknown_is_away):
            return ""
        if not any(s["on"] for s in (await self.home.light_state(list(self.cfg.leave_rooms))).values()):
            return ""  # nothing to switch off
        if not self._claimed(OFF_KIND):
            return ""
        out = await auto.propose(OFF_KIND, {}, title="Everyone is out: lights off", source="smarthome")
        return out.state
