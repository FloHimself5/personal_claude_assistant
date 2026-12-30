"""In-process MCP server "transit": departures, journeys and leave-by times (transport.rest HAFAS)."""

from __future__ import annotations

from copy import copy
from typing import Any

from claude_agent_sdk import McpSdkServerConfig, create_sdk_mcp_server, tool

from .service import TransitService

NAMES = [f"mcp__transit__{n}" for n in ("departures", "journey", "leave_by")]


def _text(s: str) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": s}]}


def create_transit_server(svc: TransitService) -> tuple[McpSdkServerConfig, list[str]]:
    @tool(
        "departures",
        "Next public-transport departures (with delays) from a stop; default: the stop nearest the "
        "user's current position (when known and away from home), else nearest home.",
        {
            "type": "object",
            "properties": {
                "stop": {
                    "type": "string",
                    "description": "stop name, address or saved place (e.g. gym); empty = home",
                },
                "limit": {"type": "integer", "description": "1-20, default 8"},
            },
        },
    )
    async def departures(args: dict[str, Any]) -> dict[str, Any]:
        return _text(await svc.departures_text(str(args.get("stop") or ""), int(args.get("limit") or 8)))

    @tool(
        "journey",
        "Public-transport connections to a place (saved place names, e.g. gym, "
        "work as destinations), from the user's current position when known and away "
        "from home, else from home. Give arrive_by OR depart_at "
        "('HH:MM' or ISO); neither = leave now.",
        {
            "type": "object",
            "properties": {
                "to": {"type": "string", "description": "address, stop or saved place name (e.g. gym)"},
                "arrive_by": {"type": "string"},
                "depart_at": {"type": "string"},
            },
            "required": ["to"],
        },
    )
    async def journey(args: dict[str, Any]) -> dict[str, Any]:
        return _text(
            await svc.journey_text(
                str(args.get("to") or ""), str(args.get("arrive_by") or ""), str(args.get("depart_at") or "")
            )
        )

    @tool(
        "leave_by",
        "When to leave (from the current position when away, else home) by public transport for an "
        "upcoming calendar appointment (today/tomorrow) "
        "with a location; event = part of its title or location, empty = the next one.",
        {"type": "object", "properties": {"event": {"type": "string"}}},
    )
    async def leave_by(args: dict[str, Any]) -> dict[str, Any]:
        return _text(await svc.leave_by(str(args.get("event") or "")))

    server = create_sdk_mcp_server(name="transit", tools=[departures, journey, leave_by])
    return server, list(NAMES)


def create_kiosk_transit_server(svc: TransitService) -> McpSdkServerConfig:
    """The same tools for a shared display: always from home. Starting at the person's current position would
    tell anybody in the room where that person is."""
    at_home = copy(svc)
    at_home.here = None
    return create_transit_server(at_home)[0]
