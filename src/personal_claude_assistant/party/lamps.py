"""Hue lamps at the party. They are slow, so they do not follow the plug's beat: every few seconds each lamp
starts a glide (`dynamics.duration`) to the colour its neighbour had, all at a steady brightness."""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

from ..config import PartyHueConfig
from ..smarthome.hue import HueError
from ..smarthome.model import build_home
from ..smarthome.service import norm, resolve, rgb_to_xy

log = logging.getLogger(__name__)

MAX_LAMPS = 8
"""One command per lamp and step, steps are 2 s or longer: at most 4 a second, the bridge takes about 10."""
PALETTE = [
    rgb_to_xy(*c)
    for c in ((255, 0, 0), (0, 60, 255), (255, 130, 0), (160, 0, 255), (0, 255, 40), (255, 0, 130))
]
PACE = 0.12
"""Seconds between two commands that follow each other (putting the lamps back)."""
FADE_BACK_MS = 400


def _effect(raw: dict[str, Any]) -> dict[str, Any] | None:
    """The body that starts the running effect (candle, fire...) again; None = no effect."""
    v2 = (raw.get("effects_v2") or {}).get("status") or {}
    if v2.get("effect") not in (None, "no_effect"):
        return {"effects_v2": {"action": {k: v2[k] for k in ("effect", "parameters") if v2.get(k)}}}
    v1 = (raw.get("effects") or {}).get("status")
    return {"effects": {"effect": v1}} if v1 not in (None, "no_effect") else None


def _no_effect(running: dict[str, Any]) -> dict[str, Any]:
    if "effects_v2" in running:
        return {"effects_v2": {"action": {"effect": "no_effect"}}}
    return {"effects": {"effect": "no_effect"}}


def look(raw: dict[str, Any]) -> dict[str, Any]:
    """Everything needed to put a lamp back (JSON, it goes into the journal)."""
    ct = raw.get("color_temperature") or {}
    xy = (raw.get("color") or {}).get("xy") or {}
    points = (raw.get("gradient") or {}).get("points") or []
    return {
        "on": bool((raw.get("on") or {}).get("on")),
        "brightness": (raw.get("dimming") or {}).get("brightness"),
        "mirek": ct.get("mirek") if ct.get("mirek_valid") else None,
        "xy": [xy["x"], xy["y"]] if "x" in xy and "y" in xy else None,
        "points": [p["color"]["xy"] for p in points if (p.get("color") or {}).get("xy")],
        "effect": _effect(raw),
    }


def _near(want: float | None, cur: float | None, by: float) -> bool:
    return want is None or (cur is not None and abs(want - cur) <= by)


def same(want: dict[str, Any], cur: dict[str, Any]) -> bool:
    if not want["on"] and not cur["on"]:
        return True
    if any(want[k] != cur[k] for k in ("on", "effect", "points")):
        return False
    if not _near(want["brightness"], cur["brightness"], 1.0):
        return False
    if want["mirek"] is not None:
        return _near(want["mirek"], cur["mirek"], 2)
    if want["xy"] is None:
        return True
    if cur["xy"] is None or cur["mirek"] is not None:
        return False
    return all(_near(a, b, 0.01) for a, b in zip(want["xy"], cur["xy"], strict=True))


def body_for(want: dict[str, Any]) -> dict[str, Any]:
    """Brightness and colour as they were (one of white, gradient, colour)."""
    body: dict[str, Any] = {"dynamics": {"duration": FADE_BACK_MS}}
    if want["brightness"]:
        body["dimming"] = {"brightness": want["brightness"]}
    if want["mirek"] is not None:
        body["color_temperature"] = {"mirek": want["mirek"]}
    elif len(want["points"]) > 1:
        body["gradient"] = {"points": [{"color": {"xy": xy}} for xy in want["points"]]}
    elif want["xy"] is not None:
        body["color"] = {"xy": {"x": want["xy"][0], "y": want["xy"][1]}}
    return body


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
        raw = {d["id"]: d for d in res.get("light", []) if d.get("id") in ids}
        scenes = []
        for s in res.get("scene", []):
            active = (s.get("status") or {}).get("active")
            group = home.group((s.get("group") or {}).get("rid", ""))
            if active in ("static", "dynamic_palette") and group and set(group.lights) & set(ids):
                action = "active" if active == "static" else active
                scenes.append({"id": s["id"], "action": action, "lights": group.lights})
        return {"lights": {i: look(raw[i]) for i in ids}, "scenes": scenes}

    async def dance(self, saved: dict[str, Any]) -> None:
        """Until cancelled. A command that is late never piles up: the step is skipped instead."""
        lamps = saved["lights"]
        if not lamps:
            return
        for i, was in lamps.items():
            if was["effect"]:  # an effect would keep running over the colours
                await self._try(i, _no_effect(was["effect"]))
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
            if cur is None or i in moving or same(want, cur):
                continue
            body = body_for(want)
            if want["on"]:
                body["on"] = {"on": True}
            await self.client.put("light", i, body)  # an off lamp gets its colour back while it is still on
            await asyncio.sleep(PACE)
            if want["effect"] and want["on"]:
                await self.client.put("light", i, want["effect"])
                await asyncio.sleep(PACE)
            if not want["on"]:
                await self.client.put("light", i, {"on": {"on": False}})
                await asyncio.sleep(PACE)
