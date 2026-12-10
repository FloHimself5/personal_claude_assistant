"""In-process MCP server "location": where_am_i, location_history, location_pause."""

from __future__ import annotations

from typing import Any

from claude_agent_sdk import McpSdkServerConfig, create_sdk_mcp_server, tool

from .service import LocationService

NAMES = [f"mcp__location__{n}" for n in ("where_am_i", "location_history", "location_pause")]


def _text(s: str) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": s}]}


def create_location_server(svc: LocationService) -> tuple[McpSdkServerConfig, list[str]]:
    @tool(
        "where_am_i",
        "The user's current location from their phone: zone (e.g. home) or a coarse address, how old it "
        "is, and the distance to home.",
        {"type": "object", "properties": {}},
    )
    async def where_am_i(args: dict[str, Any]) -> dict[str, Any]:
        return _text(await svc.where_am_i())

    @tool(
        "location_history",
        "The user's location history for one day (zone arrivals/departures and sampled points); "
        "kept for a few days only.",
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

    server = create_sdk_mcp_server(name="location", tools=[where_am_i, location_history, location_pause])
    return server, list(NAMES)
