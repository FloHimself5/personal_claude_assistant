"""In-process MCP server "commute": how to get to work right now."""

from __future__ import annotations

from typing import Any

from claude_agent_sdk import McpSdkServerConfig, create_sdk_mcp_server, tool

from .service import CommuteService

NAMES = ["mcp__commute__commute_now"]
COMMUTE_PROMPT = 'Commute: for "how do I get to work?" call commute_now (car with traffic + next trains).'


def create_commute_server(svc: CommuteService) -> tuple[McpSdkServerConfig, list[str]]:
    @tool(
        "commute_now",
        "Current way to the configured work address: car time with live traffic and the next public "
        "transport connections from home, plus a short recommendation. Same logic as the briefing.",
        {"type": "object", "properties": {}},
    )
    async def commute_now(args: dict[str, Any]) -> dict[str, Any]:
        return {"content": [{"type": "text", "text": await svc.now_text()}]}

    return create_sdk_mcp_server(name="commute", tools=[commute_now]), list(NAMES)
