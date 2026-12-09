"""`context_mute` tool (attached to the in-process memory server)."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from claude_agent_sdk import SdkMcpTool, tool

from .service import ContextService

TOOL_NAME = "context_mute"


def context_mute(svc: ContextService, args: dict[str, Any], now: datetime | None = None) -> str:
    try:
        days = int(args.get("days", 7))
    except (TypeError, ValueError):
        days = 7
    today = svc.local(now or datetime.now().astimezone()).date()
    return svc.mute(str(args.get("topic", "")), days, today)


def create_context_tool(svc: ContextService) -> SdkMcpTool:
    @tool(
        TOOL_NAME,
        "Stop day-context remarks on a topic for N days (0 = unmute).",
        {
            "type": "object",
            "properties": {
                "topic": {"type": "string", "enum": ["health", "calendar", "all"]},
                "days": {"type": "integer", "minimum": 0, "maximum": 365},
            },
            "required": ["topic", "days"],
        },
    )
    async def mute(args: dict[str, Any]) -> dict[str, Any]:
        return {"content": [{"type": "text", "text": context_mute(svc, args)}]}

    return mute
