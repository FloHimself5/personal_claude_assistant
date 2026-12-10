"""In-process MCP server "driving": car travel time with live traffic (TomTom)."""

from __future__ import annotations

from typing import Any

from claude_agent_sdk import McpSdkServerConfig, create_sdk_mcp_server, tool

from .service import DrivingService

NAMES = ["mcp__driving__drive_time"]


def create_driving_server(svc: DrivingService) -> tuple[McpSdkServerConfig, list[str]]:
    @tool(
        "drive_time",
        "Car travel time with live traffic (duration, traffic delay, distance) to a place; from the user's "
        "current position when known and away from home, else home, unless origin is given. With arrive_by "
        "('HH:MM' or ISO) also says when to leave.",
        {
            "type": "object",
            "properties": {
                "destination": {"type": "string", "description": "address or place name"},
                "origin": {"type": "string", "description": "optional start address; empty = current/home"},
                "arrive_by": {"type": "string"},
            },
            "required": ["destination"],
        },
    )
    async def drive_time(args: dict[str, Any]) -> dict[str, Any]:
        a = {k: str(args.get(k) or "") for k in ("destination", "origin", "arrive_by")}
        text = await svc.drive_time_text(a["destination"], a["origin"], a["arrive_by"])
        return {"content": [{"type": "text", "text": text}]}

    server = create_sdk_mcp_server(name="driving", tools=[drive_time])
    return server, list(NAMES)
