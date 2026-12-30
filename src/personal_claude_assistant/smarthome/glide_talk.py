"""The colour glide in words: the phrases without a model run ("Farbverlauf Ozean langsam"), the model's tool,
and what the app reads about it."""

from __future__ import annotations

import logging
import re
from collections.abc import Callable
from typing import Any

from claude_agent_sdk import McpSdkServerConfig, SdkMcpTool, create_sdk_mcp_server, tool

from ..config import GlideConfig
from ..core import kiosk
from ..core.interfaces import IncomingMessage
from .hue import HueError
from .model import Home
from .palettes import DEFAULT_PALETTE, DEFAULT_SPEED, PALETTES, SPEEDS
from .service import HomeService, norm, resolve, target_ids

log = logging.getLogger(__name__)

MAX_LEN = 80
NAMES = ["mcp__homeglide__light_glide"]
GLIDE_PROMPT = (
    'Light mode "Colour glide" (German "Farbverlauf"): colour lamps move softly from colour to colour until '
    "ended. Tool `light_glide`; brightness is changed with `light_set` while it runs."
)

_CALL = re.compile(r"^(?:(?:hey|hei|hi|hallo|hello|ok|okay) )?jarvis ")
_NAME = re.compile(r"\b(?:colou?r ?glid(?:e|es|ing)|farb ?verl(?:auf|aeufe|aufe))\b")
_OFF = {"off", "aus", "stop", "stopp", "stoppe", "stoppen", "beende", "beenden", "ende", "end", "ausschalten"}
_ON = {
    "on",
    "an",
    "ein",
    "start",
    "starte",
    "starten",
    "mach",
    "mache",
    "schalte",
    "turn",
    "switch",
    "einschalten",
}
_SMALL = {
    "the", "a", "in", "im", "with", "to", "please", "colours", "colors", "der", "die", "das", "den", "dem",
    "einen", "mit", "auf", "bitte", "farben", "fuer", "for", "at",
}  # fmt: skip
_GERMAN = re.compile(r"\bfarb ?verl")

LINES = {
    "en": {
        "on": "Colour glide: {palette}, {speed}.",
        "off": "The colours rest, the lamps are as before.",
        "idle": "No colour glide is running.",
        "none": 'No colour lamp is on. Name one, for example "colour glide living room".',
        "plain": "{name} cannot show colours.",
        "failed": "The Hue bridge does not answer.",
    },
    "de": {
        "on": "Farbverlauf: {palette}, {speed}.",
        "off": "Die Farben ruhen, die Lampen sind wie vorher.",
        "idle": "Es läuft kein Farbverlauf.",
        "none": "Keine Farblampe ist an. Nenne eine, zum Beispiel „Farbverlauf Flur“.",
        "plain": "{name} kann keine Farben zeigen.",
        "failed": "Die Hue-Bridge antwortet nicht.",
    },
}


def _take(text: str, choices: dict[str, Any]) -> tuple[str | None, str]:
    """(id of the choice named in the text, the text without its name)."""
    for c in choices.values():
        for w in c.words:
            if re.search(rf"\b{w}\b", text):
                return c.id, " ".join(re.sub(rf"\b{w}\b", " ", text, count=1).split())
    return None, text


def pick(text: str, choices: dict[str, Any]) -> str | None:
    """Id of a palette or speed for one of its names (either language); raises ValueError."""
    t = norm(text)
    if not t:
        return None
    for c in choices.values():
        if t in (c.id, norm(c.en), norm(c.de), *c.words):
            return c.id
    raise ValueError(f"'{text}' is unknown, choose from: {', '.join(choices)}")


def wish(text: str) -> tuple[bool, str | None, str | None, str, bool] | None:
    """(on, palette, speed, what is left: the name of a lamp or room, German); None = something else."""
    if len(text) > MAX_LEN or "\n" in text.strip():
        return None
    t = _CALL.sub("", norm(text) + " ").strip()
    if len(_NAME.findall(t)) != 1:
        return None
    german = bool(_GERMAN.search(t))
    t = " ".join(_NAME.sub(" ", t).split())
    palette, t = _take(t, PALETTES)
    speed, t = _take(t, SPEEDS)
    words = t.split()
    off = any(w in _OFF for w in words)
    if off and (palette or speed):
        return None
    left = [w for w in words if w not in _OFF | _ON | _SMALL]
    return not off, palette, speed, " ".join(left), german


class GlideTalk:
    def __init__(self, home: HomeService, cfg: GlideConfig, lang: Callable[[], str] = lambda: "en") -> None:
        self.home, self.cfg, self.lang = home, cfg, lang

    async def handle(self, msg: IncomingMessage) -> str | None:
        """Intercept (Feature.intercepts); None = the message goes on to Jarvis."""
        if msg.written is not None or (w := wish(msg.text)) is None:  # written: sent hours ago, too late
            return None
        on, palette, speed, name, german = w
        lang = "de" if german else kiosk._langs.get(msg.session_key) or self.lang()
        lines = LINES.get(lang, LINES["en"])
        try:
            home = await self.home.home(force=True)
            ids = None
            if name:
                t = resolve(home, name, self.home.aliases)
                if t is None or norm(t.name) != name:  # not exactly a lamp or room: leave it to the model
                    return None
                ids, name = target_ids(t), t.name
            key, ids = await self.do(home, on, ids, palette, speed)
        except HueError:
            return None if name else lines["failed"]
        log.info("colour glide: phrase -> %s", key)
        how = self.home.glide.view().get(ids[0]) if key == "on" and self.home.glide else None
        p, s = (
            PALETTES[(how or {}).get("palette", DEFAULT_PALETTE)],
            SPEEDS[(how or {}).get("speed", DEFAULT_SPEED)],
        )
        words = (p.de, s.de.lower()) if lang == "de" else (p.en, s.en.lower())
        return lines[key].format(palette=words[0], speed=words[1], name=name)

    # anybody in the room may say it: it only changes lights, which the kiosk may switch anyway
    handle.kiosk_safe = True  # type: ignore[attr-defined]

    async def do(
        self, home: Home, on: bool, ids: list[str] | None, palette: str | None, speed: str | None
    ) -> tuple[str, list[str]]:
        """(key of the answer, lamps); ids None = no lamp was named. Raises HueError, ValueError."""
        glide = self.home.glide
        assert glide is not None
        if not on:
            found = await glide.finish(ids)
            return ("off" if found else "idle"), found
        named = ids is not None
        if ids is None:
            ids = list(glide.view()) or self._usual(home)
        started = await glide.start(home, ids, palette, speed)
        return ("on" if started else "plain" if named else "none"), started

    def _usual(self, home: Home) -> list[str]:
        if not self.cfg.lights:
            return [i for i, lt in home.lights.items() if lt.on and lt.color]
        ids: list[str] = []
        for name in self.cfg.lights:
            t = resolve(home, name, self.home.aliases)
            if t is not None and norm(t.name) == norm(name):
                ids += target_ids(t)
            else:
                log.warning(
                    "colour glide: an entry of smarthome.glide.lights is not a known lamp, room or group"
                )
        return ids


def glide_tools(talk: GlideTalk) -> list[SdkMcpTool[Any]]:
    @tool(
        "light_glide",
        'The light mode "Colour glide" / "Farbverlauf": start it, change palette or speed while it runs, or '
        "it (the lamps go back to how they were). Without target: the lamps that glide or are on.",
        {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["start", "stop"]},
                "target": {"type": "string", "description": "Light, room, zone or group name, or 'all'"},
                "palette": {"type": "string", "enum": list(PALETTES), "description": "Default candle"},
                "speed": {"type": "string", "enum": list(SPEEDS), "description": "Default slow"},
            },
            "required": ["action"],
        },
    )
    async def light_glide(args: dict[str, Any]) -> dict[str, Any]:
        return {"content": [{"type": "text", "text": await run_tool(talk, args)}]}

    return [light_glide]


async def run_tool(talk: GlideTalk, args: dict[str, Any]) -> str:
    name = str(args.get("target") or "").strip()
    try:
        palette = pick(str(args.get("palette") or ""), PALETTES)
        speed = pick(str(args.get("speed") or ""), SPEEDS)
        home = await talk.home.home(force=True)
        ids = None
        if name:
            t = resolve(home, name, talk.home.aliases)
            if t is None:
                return f"No light, room or zone matches '{name}'."
            ids, name = target_ids(t), t.name
        key, ids = await talk.do(home, args.get("action") != "stop", ids, palette, speed)
    except (HueError, ValueError) as e:
        return str(e)
    if key != "on" or talk.home.glide is None:
        return LINES["en"][key].format(name=name)
    how = talk.home.glide.view().get(ids[0], {})
    lamps = ", ".join(home.lights[i].name for i in ids)
    return f"Colour glide on ({how.get('palette')}, {how.get('speed')}): {lamps}."


def create_glide_server(talk: GlideTalk) -> tuple[McpSdkServerConfig, list[str]]:
    return create_sdk_mcp_server(name="homeglide", tools=glide_tools(talk)), list(NAMES)


def create_kiosk_glide_server(talk: GlideTalk) -> tuple[McpSdkServerConfig, list[str]]:
    """For the kiosk's model, when the words were misheard: like the bare phrase, it cannot name a lamp."""

    @tool(
        "colour_glide",
        'The light mode "Colour glide" / "Farbverlauf": colour lamps move softly from colour to colour. '
        "start when somebody asks for it or the words sound like it, stop to end it (the lamps go back). It "
        "chooses the lamps itself.",
        {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["start", "stop"]},
                "palette": {"type": "string", "enum": list(PALETTES)},
                "speed": {"type": "string", "enum": list(SPEEDS)},
            },
            "required": ["action"],
        },
    )
    async def colour_glide(args: dict[str, Any]) -> dict[str, Any]:
        text = await run_tool(talk, {k: args.get(k) for k in ("action", "palette", "speed")})
        return {"content": [{"type": "text", "text": text}]}

    return create_sdk_mcp_server(name="kiosk_glide", tools=[colour_glide]), ["mcp__kiosk_glide__colour_glide"]


def add_to_json(out: dict[str, Any], view: dict[str, dict[str, str]]) -> None:
    """`GET /home`: the choices, and `glide` on every light and group in the mode (docs/app-api.md)."""
    out["glide"] = {
        "palettes": [
            {"id": p.id, "name": {"en": p.en, "de": p.de}, "colors": p.hex} for p in PALETTES.values()
        ],
        "speeds": [
            {"id": s.id, "name": {"en": s.en, "de": s.de}, "seconds": s.seconds} for s in SPEEDS.values()
        ],
        "default": {"palette": DEFAULT_PALETTE, "speed": DEFAULT_SPEED},
    }
    for light in out["other_lights"]:
        light["glide"] = view.get(light["id"])
    for g in out["groups"]:
        for light in g["lights"]:
            light["glide"] = view.get(light["id"])
        g["glide"] = next((x["glide"] for x in g["lights"] if x["glide"]), None)
