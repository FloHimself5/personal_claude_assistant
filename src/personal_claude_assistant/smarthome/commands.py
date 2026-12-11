"""`/light` (alias `/licht`): instant Hue control without the LLM.

/light                      status card (room toggles, all off)
/light on|off [target]      target = light/room/zone name, default all   (an/ein/aus work too)
/light 50% [target]         brightness (0% = off)
/light <color> [target]     red/rot, warm, kalt, #ff8800 ...
/light <scene> [room]       recall a scene
"""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable, Mapping
from typing import Any

from ..core.interfaces import Card, CardButton, CardSection, Channel, OutgoingMessage
from .hue import HueError
from .model import Home
from .service import HomeService, alias_lights, parse_color, shadowed_groups, status_text

USAGE = "Usage: /light [on|off [target]] · /light 50% [target] · /light <color|scene> [target]"
ON_WORDS = {"on": True, "an": True, "ein": True, "off": False, "aus": False}
MAX_ROOM_BUTTONS = 10


def status_card(home: Home, aliases: dict[str, list[str]] | None = None) -> Card:
    sections = []
    buttons: list[CardButton] = []
    for name, members in (aliases or {}).items():
        lts = alias_lights(home, members)
        if lts:
            state = "on" if any(x.on for x in lts) else "off"
            sections.append(
                CardSection(f"{name} · group · {state}", [f"{'●' if x.on else '○'} {x.name}" for x in lts])
            )
    hidden = shadowed_groups(home, aliases)
    for g in home.groups:
        if g.id in hidden:
            continue
        lines = []
        for lid in g.lights:
            lt = home.lights.get(lid)
            if lt is None:
                continue
            dot = "●" if lt.on else "○"
            pct = f" {lt.brightness}%" if lt.on and lt.brightness is not None else ""
            lines.append(f"{dot} {lt.name}{pct}")
        scene = next((s.name for s in home.scenes_of(g.id) if s.active), "")
        state = (f"on {g.brightness}%" if g.brightness is not None else "on") if g.on else "off"
        head = f"{g.name} · {state}" + (f" · {scene}" if scene else "")
        sections.append(CardSection(head, lines))
        if len(buttons) < MAX_ROOM_BUTTONS:
            verb = "off" if g.on else "on"
            buttons.append(CardButton(f"{g.name} {verb}", f"say:/light {verb} {g.name}"))
    loose = home.loose_lights()
    if loose:
        sections.append(CardSection("Other", [f"{'●' if lt.on else '○'} {lt.name}" for lt in loose]))
    any_on = any(lt.on for lt in home.lights.values())
    buttons.append(CardButton("All off" if any_on else "All on", f"say:/light {'off' if any_on else 'on'}"))
    on_count = sum(lt.on for lt in home.lights.values())
    return Card(
        title="Lights",
        subtitle=f"{on_count} of {len(home.lights)} on",
        accent="ok" if any_on else "default",
        sections=sections,
        buttons=buttons,
    )


async def run_light(svc: HomeService, arg: str) -> str:
    """Text reply for a non-empty `/light` argument."""
    words = arg.split()
    first = words[0].lower()
    rest = " ".join(words[1:])
    if first in ON_WORDS:
        return await svc.set(rest or "all", on=ON_WORDS[first])
    if len(words) > 1 and words[-1].lower() in ON_WORDS:  # "/light kitchen off"
        return await svc.set(" ".join(words[:-1]), on=ON_WORDS[words[-1].lower()])
    pct = next((w for w in words if re.fullmatch(r"\d{1,3}%?", w)), None)
    if pct is not None:
        target = " ".join(w for w in words if w is not pct) or "all"
        return await svc.set(target, brightness=float(pct.rstrip("%")))
    try:
        parse_color(first)
        return await svc.set(rest or "all", color=words[0])
    except ValueError:
        pass
    try:
        home = await svc.home()
    except HueError as e:
        return str(e)
    for cut in range(1, len(words) + 1):  # "<scene> [room]": shortest scene name with a matching room
        name, room = " ".join(words[:cut]), " ".join(words[cut:]) or None
        if svc.find_scenes(home, name, room):
            return await svc.scene(name, room)
    return f"No scene, color or command '{arg}'. {USAGE}"


def light_command(svc: HomeService, channels: Mapping[str, Channel]) -> Callable[[Any, str], Awaitable[str]]:
    """Router command handler; the plain status posts its own card and returns ""."""

    async def handle(msg: Any, arg: str) -> str:
        arg = arg.strip()
        if arg and arg.lower() not in ("status", "help"):
            return await run_light(svc, arg)
        if arg.lower() == "help":
            return USAGE
        try:
            home = await svc.home(force=True)
        except HueError as e:
            return str(e)
        text = status_text(home, svc.aliases)
        await channels[msg.channel].send(
            OutgoingMessage(msg.chat_id, text, reply_to=msg.message_id, card=status_card(home, svc.aliases))
        )
        return ""

    return handle
