"""In-process MCP server "football": favourite clubs' last result and next match (OpenLigaDB)."""

from typing import Any

from claude_agent_sdk import McpSdkServerConfig, create_sdk_mcp_server, tool

from ..football.service import FootballService


async def football_status(svc: FootballService) -> str:
    lines = await svc.lines()
    if not lines:
        return "No recent result or upcoming match found (or OpenLigaDB unavailable)."
    return "\n".join(lines)


def create_football_server(svc: FootballService) -> tuple[McpSdkServerConfig, list[str]]:
    @tool(
        "football_status",
        "Favourite clubs (config): last result of the past week and next match (Europe/Berlin time).",
        {"type": "object", "properties": {}},
    )
    async def status(args: dict[str, Any]) -> dict[str, Any]:
        return {"content": [{"type": "text", "text": await football_status(svc)}]}

    server = create_sdk_mcp_server(name="football", tools=[status])
    return server, ["mcp__football__football_status"]
