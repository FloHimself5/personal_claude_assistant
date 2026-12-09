"""In-process MCP server "health": compact daily health summaries (sleep, RHR, steps, workouts)."""

from typing import Any

from claude_agent_sdk import McpSdkServerConfig, create_sdk_mcp_server, tool

from ..health.format import compact


async def health_summary(svc: Any, args: dict[str, Any]) -> str:
    try:
        n = max(1, min(int(args.get("days") or 1), 30))
    except (TypeError, ValueError):
        n = 1
    try:
        return compact(await svc.days(n), svc.tz)
    except Exception as e:  # auth, network: tell the model, don't raise
        return f"Health data unavailable ({type(e).__name__})."


def create_health_server(svc: Any) -> tuple[McpSdkServerConfig, list[str]]:
    @tool(
        "health_summary",
        "Sleep, resting HR, steps, workouts per day (watch data).",
        {
            "type": "object",
            "properties": {
                "days": {"type": "integer", "minimum": 1, "maximum": 30, "description": "1 = today"}
            },
        },
    )
    async def summary(args: dict[str, Any]) -> dict[str, Any]:
        return {"content": [{"type": "text", "text": await health_summary(svc, args)}]}

    server = create_sdk_mcp_server(name="health", tools=[summary])
    return server, ["mcp__health__health_summary"]
