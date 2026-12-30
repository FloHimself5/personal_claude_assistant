"""How a Hue lamp looks, as JSON, and how to put it back to that (the party and the colour glide)."""

from __future__ import annotations

import asyncio
from typing import Any

from .model import build_home

PACE = 0.12
"""Seconds between two commands that follow each other (putting the lamps back)."""
FADE_BACK_MS = 400


def effect_of(raw: dict[str, Any]) -> dict[str, Any] | None:
    """The body that starts the running effect (candle, fire...) again; None = no effect."""
    v2 = (raw.get("effects_v2") or {}).get("status") or {}
    if v2.get("effect") not in (None, "no_effect"):
        return {"effects_v2": {"action": {k: v2[k] for k in ("effect", "parameters") if v2.get(k)}}}
    v1 = (raw.get("effects") or {}).get("status")
    return {"effects": {"effect": v1}} if v1 not in (None, "no_effect") else None


def no_effect(running: dict[str, Any]) -> dict[str, Any]:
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
        "effect": effect_of(raw),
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


def active_scenes(res: dict[str, list[dict[str, Any]]], ids: set[str]) -> list[dict[str, Any]]:
    """`[{id, action, lights}]`: the scenes that are on now in a room or zone with one of these lamps."""
    home, scenes = build_home(res), []
    for s in res.get("scene", []):
        active = (s.get("status") or {}).get("active")
        group = home.group((s.get("group") or {}).get("rid", ""))
        if active in ("static", "dynamic_palette") and group and set(group.lights) & ids:
            action = "active" if active == "static" else active
            scenes.append({"id": s["id"], "action": action, "lights": group.lights})
    return scenes


async def put_lamp_back(
    client: Any, i: str, want: dict[str, Any], cur: dict[str, Any], pace: float = PACE
) -> None:
    """Raises HueError when the bridge does not take it."""
    if same(want, cur):
        return
    body = body_for(want)
    if want["on"]:
        body["on"] = {"on": True}
    await client.put("light", i, body)  # an off lamp gets its colour back while it is still on
    await asyncio.sleep(pace)
    if want["effect"] and want["on"]:
        await client.put("light", i, want["effect"])
        await asyncio.sleep(pace)
    if not want["on"]:
        await client.put("light", i, {"on": {"on": False}})
        await asyncio.sleep(pace)
