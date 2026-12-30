"""Hue lamps at the party. They are slow, so they do not follow the plug's beat: every few seconds each lamp
starts a glide (`dynamics.duration`) to the colour its neighbour had, all at a steady brightness."""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

from ..config import PartyHueConfig
from ..smarthome.hue import HueError
from ..smarthome.look import active_scenes, look, no_effect, put_lamp_back
from ..smarthome.model import build_home
from ..smarthome.palettes import PALETTES
from ..smarthome.service import norm, resolve

log = logging.getLogger(__name__)

MAX_LAMPS = 8
"""One command per lamp and step, steps are 2 s or longer: at most 4 a second, the bridge takes about 10."""
PALETTE = PALETTES["party"].xy
PACE = 0.12
"""Seconds between two commands that follow each other (stopping the effects)."""
GLIDE_WAITS = 100.0
"""The colour glide (smarthome/glide.py) leaves the lamps to the party for so many seconds at most."""


class Lamps:
    def __init__(self, home: Any, cfg: PartyHueConfig) -> None:
        self.home, self.client = home, home.client
        self.names = cfg.lights
        self.step = cfg.step_seconds
        self.glide = min(cfg.transition_seconds, cfg.step_seconds)
        self.settle = 0.5

    async def capture(self) -> dict[str, Any]:
        """`{"lights": {id: look}, "scenes": [{id, action, lights}]}` of the lamps to play with.
        Raises HueError when the bridge does not answer."""
        res = await self.client.resources(force=True)
        home = build_home(res)
        found: list[str] = []
        for name in self.names:
            t = resolve(home, name, self.home.aliases)
            if t is None or norm(t.name) != norm(name):  # a similar name is not the lamp the owner chose
                log.warning("party: an entry of party.hue.lights is not a known lamp, room or group")
                continue
            for m in t.members or [t]:
                found += [m.light.id] if m.light else m.group.lights if m.group else []
        ids = [i for i in dict.fromkeys(found) if home.lights[i].color][:MAX_LAMPS]
        await self._glide_waits(ids)
        raw = {d["id"]: d for d in res.get("light", []) if d.get("id") in ids}
        return {"lights": {i: look(raw[i]) for i in ids}, "scenes": active_scenes(res, set(ids))}

    async def dance(self, saved: dict[str, Any]) -> None:
        """Until cancelled. A command that is late never piles up: the step is skipped instead."""
        lamps = saved["lights"]
        if not lamps:
            return
        for i, was in lamps.items():
            if was["effect"]:  # an effect would keep running over the colours
                await self._try(i, no_effect(was["effect"]))
                await asyncio.sleep(PACE)
        started, tick, warned = time.monotonic(), 0, False
        dark = {i for i, was in lamps.items() if not was["on"]}
        while True:
            jobs = []
            for n, i in enumerate(lamps):
                x, y = PALETTE[(tick + n) % len(PALETTE)]
                body: dict[str, Any] = {
                    "color": {"xy": {"x": round(x, 4), "y": round(y, 4)}},
                    "dynamics": {"duration": int(self.glide * 1000)},
                }
                if i in dark:
                    body["on"] = {"on": True}
                jobs.append(self._try(i, body))
            done = await asyncio.gather(*jobs)
            dark -= {i for i, ok in zip(lamps, done, strict=True) if ok}
            if not all(done) and not warned:
                warned = True
                log.warning("party: the Hue bridge did not take a command")
            now = time.monotonic() - started
            tick = int(now / self.step) + 1
            if tick * self.step - now < self.step / 2:  # the last command was late: let its glide finish
                tick += 1
            await asyncio.sleep(tick * self.step - now)

    async def _try(self, light: str, body: dict[str, Any]) -> bool:
        try:
            await asyncio.wait_for(self.client.put("light", light, body), self.step)
        except (HueError, TimeoutError):
            return False
        return True

    async def put_back(self, saved: dict[str, Any], *, scenes: bool) -> None:
        """Raises HueError when the bridge does not take it. scenes: also make the scene active again that
        was; wrong long after the party, since it sets the other lamps of the room, too."""
        await self._glide_waits(list(saved["lights"]))
        moving: set[str] = set()  # lamps of a moving scene have no fixed colours to compare with
        if scenes and saved["scenes"]:
            for s in saved["scenes"]:
                await self.client.put("scene", s["id"], {"recall": {"action": s["action"]}})
                if s["action"] == "dynamic_palette":
                    moving |= set(s["lights"])
            await asyncio.sleep(self.settle)
        res = await self.client.resources(force=True)
        now = {d["id"]: look(d) for d in res.get("light", []) if d.get("id")}
        for i, want in saved["lights"].items():
            cur = now.get(i)
            if cur is not None and i not in moving:
                await put_lamp_back(self.client, i, want, cur)
        if glide := getattr(self.home, "glide", None):
            await glide.unpause(list(saved["lights"]))

    async def _glide_waits(self, ids: list[str]) -> None:
        """A colour glide that runs goes on after the party, from the colours the lamps are put back to."""
        if glide := getattr(self.home, "glide", None):
            await glide.pause(ids, GLIDE_WAITS)
