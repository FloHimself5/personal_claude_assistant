"""In-process MCP server "location": where_am_i, location_history, location_pause and saved places
(location_zones, location_set_zone, location_remove_zone — the last two ask the user via buttons)."""

from __future__ import annotations

from typing import Any

from claude_agent_sdk import McpSdkServerConfig, create_sdk_mcp_server, tool

from .service import Choose, LocationService

TOOLS = (
    "where_am_i",
    "location_history",
    "location_pause",
    "location_zones",
    "location_set_zone",
    "location_remove_zone",
)
NAMES = [f"mcp__location__{n}" for n in TOOLS]


def _text(s: str) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": s}]}


def _num(v: Any) -> float | None:
    if v is None or v == "":
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def create_location_server(
    svc: LocationService, choose: Choose | None = None
) -> tuple[McpSdkServerConfig, list[str]]:
    @tool(
        "where_am_i",
        "The user's current location from their phone: the saved place (zone, e.g. home) they are in or a "
        "coarse address, how old it is, and the distance to home (or that no home is saved yet).",
        {"type": "object", "properties": {}},
    )
    async def where_am_i(args: dict[str, Any]) -> dict[str, Any]:
        return _text(await svc.where_am_i())

    @tool(
        "location_history",
        "The user's location history for one day: zone arrivals/departures and sampled stored points "
        "(raw positions, not saved places); kept for a few days only.",
        {
            "type": "object",
            "properties": {"day": {"type": "string", "description": "today | yesterday | YYYY-MM-DD"}},
        },
    )
    async def location_history(args: dict[str, Any]) -> dict[str, Any]:
        return _text(svc.history(str(args.get("day") or "today")))

    @tool(
        "location_pause",
        "Pause location tracking (incoming positions are dropped) for some hours, until resumed "
        "(hours empty/0), or resume it (resume=true).",
        {
            "type": "object",
            "properties": {"hours": {"type": "number"}, "resume": {"type": "boolean"}},
        },
    )
    async def location_pause(args: dict[str, Any]) -> dict[str, Any]:
        if args.get("resume"):
            return _text(svc.resume())
        try:
            hours = float(args.get("hours") or 0)
        except (TypeError, ValueError):
            return _text("Error: hours must be a number.")
        return _text(svc.pause(hours if hours > 0 else None))

    @tool(
        "location_zones",
        "List the saved places (zones: named circles like home/work, with source) and the number of stored "
        "points. Stored points are raw position history, NOT places — never call them saved locations.",
        {"type": "object", "properties": {}},
    )
    async def location_zones(args: dict[str, Any]) -> dict[str, Any]:
        return _text(svc.zones_text())

    @tool(
        "location_set_zone",
        "Save or replace a place (zone), e.g. home or gym. Saved places are used later by drive_time and "
        "the transit tools as destinations ('how long to the gym'); call this when the user says where a "
        "place is ('my gym is at ...'). Default position: the user's current phone position "
        "(must be fresh and accurate, else it says how to refresh). Or give address (geocoded) or lat+lon. "
        "Always asks the user with Save/Cancel buttons before saving.",
        {
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "e.g. home, work, gym"},
                "radius_m": {"type": "number", "description": "circle radius in metres (default 150)"},
                "address": {"type": "string", "description": "street address to geocode (optional)"},
                "lat": {"type": "number"},
                "lon": {"type": "number"},
            },
            "required": ["name"],
        },
    )
    async def location_set_zone(args: dict[str, Any]) -> dict[str, Any]:
        radius = _num(args.get("radius_m"))
        return _text(
            await svc.set_zone(
                str(args.get("name") or ""),
                choose,
                radius if radius is not None else 150,
                _num(args.get("lat")),
                _num(args.get("lon")),
                str(args.get("address") or "") or None,
            )
        )

    @tool(
        "location_remove_zone",
        "Remove a place the user saved by chat (asks with buttons first). Config/OwnTracks zones can't be "
        "removed here.",
        {"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"]},
    )
    async def location_remove_zone(args: dict[str, Any]) -> dict[str, Any]:
        return _text(await svc.remove_zone(str(args.get("name") or ""), choose))

    server = create_sdk_mcp_server(
        name="location",
        tools=[
            where_am_i,
            location_history,
            location_pause,
            location_zones,
            location_set_zone,
            location_remove_zone,
        ],
    )
    return server, list(NAMES)
