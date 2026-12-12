"""In-process MCP server "home": home_status, light_set, scene_activate (Philips Hue)."""

from __future__ import annotations

from typing import Any

from claude_agent_sdk import McpSdkServerConfig, SdkMcpTool, create_sdk_mcp_server, tool

from .service import HomeService

TOOLS = ("home_status", "light_set", "scene_activate")
NAMES = [f"mcp__home__{n}" for n in TOOLS]

HOME_PROMPT = (
    "## Smart home\nHue lights: `light_set` (on/off, brightness, color, white temperature), `home_status` "
    'and `scene_activate` via search. Just do it when asked ("Licht aus", "etwas gemütlicher") and confirm '
    "in a few words. Never skip `light_set` because a status says the light is already in that state: "
    "send the command anyway (it is idempotent). `/light` gives the user instant control without you."
)


def _text(s: str) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": s}]}


def _bool(v: Any) -> bool | None:
    if v is None or v == "":
        return None
    if isinstance(v, bool):
        return v
    return str(v).strip().lower() in ("true", "1", "on", "an", "ein", "yes")


def _num(v: Any) -> float | None:
    if v is None or v == "":
        return None
    try:
        return float(str(v).rstrip("%"))
    except ValueError:
        return None


def home_tools(svc: HomeService) -> list[SdkMcpTool[Any]]:
    @tool(
        "home_status",
        "Live Hue state (fresh read) by room/zone: on/off, brightness %, active scene, "
        "and the scene names per room.",
        {"type": "object", "properties": {}},
    )
    async def home_status(args: dict[str, Any]) -> dict[str, Any]:
        text = await svc.status_text()
        try:
            home = await svc.home()
            scenes = [
                f"{g.name}: {', '.join(s.name for s in home.scenes_of(g.id))}"
                for g in home.groups
                if home.scenes_of(g.id)
            ]
            if scenes:
                text += "\nScenes — " + " | ".join(scenes)
        except Exception:
            pass
        return _text(text)

    @tool(
        "light_set",
        "Switch/dim/color a Hue light, room or zone (fuzzy name, German fine) or 'all'. Give only what "
        "should change; nothing given toggles. brightness 0 = off.",
        {
            "type": "object",
            "properties": {
                "target": {"type": "string", "description": "Light, room or zone name, or 'all'"},
                "on": {"type": "boolean"},
                "brightness": {"type": "number", "description": "0-100 %"},
                "color": {"type": "string", "description": "Color name (red/rot, warm, ...) or #rrggbb"},
                "ct": {
                    "type": ["number", "string"],
                    "description": "White temperature: Kelvin (2200-6500) or warm|neutral|cold",
                },
            },
            "required": ["target"],
        },
    )
    async def light_set(args: dict[str, Any]) -> dict[str, Any]:
        return _text(
            await svc.set(
                str(args.get("target") or "all"),
                on=_bool(args.get("on")),
                brightness=_num(args.get("brightness")),
                color=str(args["color"]) if args.get("color") else None,
                ct=args.get("ct"),
            )
        )

    @tool(
        "scene_activate",
        "Recall a Hue scene by name (fuzzy); give room when the same scene name exists in several rooms.",
        {
            "type": "object",
            "properties": {"name": {"type": "string"}, "room": {"type": "string"}},
            "required": ["name"],
        },
    )
    async def scene_activate(args: dict[str, Any]) -> dict[str, Any]:
        room = str(args.get("room") or "").strip() or None
        return _text(await svc.scene(str(args.get("name") or ""), room))

    return [home_status, light_set, scene_activate]


def create_home_server(svc: HomeService) -> tuple[McpSdkServerConfig, list[str]]:
    return create_sdk_mcp_server(name="home", tools=home_tools(svc)), list(NAMES)
