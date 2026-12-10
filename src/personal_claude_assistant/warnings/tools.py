"""In-process MCP server "warnings": active DWD weather warnings."""

from __future__ import annotations

from typing import Any

from claude_agent_sdk import McpSdkServerConfig, create_sdk_mcp_server, tool

from .service import WarningsService


def create_warnings_server(svc: WarningsService) -> tuple[McpSdkServerConfig, list[str]]:
    @tool(
        "weather_warnings",
        "Active official DWD weather warnings (storm, frost, thunderstorm, heat …) for the user's location.",
        {"type": "object", "properties": {}},
    )
    async def warnings(args: dict[str, Any]) -> dict[str, Any]:
        return {"content": [{"type": "text", "text": await svc.status()}]}

    server = create_sdk_mcp_server(name="warnings", tools=[warnings])
    return server, ["mcp__warnings__weather_warnings"]
