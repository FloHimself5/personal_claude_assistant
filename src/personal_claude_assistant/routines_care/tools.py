"""In-process MCP server "care": set up recurring medication/routine reminders from chat."""

from __future__ import annotations

from typing import Any

from claude_agent_sdk import McpSdkServerConfig, create_sdk_mcp_server, tool

from .service import CareService, days_text

NAMES = [
    "mcp__care__add_routine_reminder",
    "mcp__care__list_routine_reminders",
    "mcp__care__remove_routine_reminder",
    "mcp__care__mark_routine_taken",
    "mcp__care__care_log",
]
CARE_PROMPT = (
    'Care reminders: for a recurring medication/routine reminder ("remind me daily at 8 to take vitamin D") '
    "call add_routine_reminder (24 h time, days = daily|weekdays|mon,thu). Each pings with a Taken button, "
    "follows up once after ~30 min, then stops. Use care_log for the weekly review. Everything stays local."
)


def _text(s: str) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": s}]}


def create_care_server(svc: CareService) -> tuple[McpSdkServerConfig, list[str]]:
    @tool(
        "add_routine_reminder",
        "Add a recurring medication/routine reminder with a Taken button.",
        {
            "type": "object",
            "properties": {
                "text": {"type": "string"},
                "time": {"type": "string", "description": "HH:MM, 24 h"},
                "days": {"type": "string", "description": "daily (default), weekdays, weekend, mon,thu"},
            },
            "required": ["text", "time"],
        },
    )
    async def add(args: dict[str, Any]) -> dict[str, Any]:
        try:
            m = svc.add(str(args.get("text", "")), str(args.get("time", "")), args.get("days"))
        except ValueError as e:
            return _text(f"Error: {e}")
        return _text(f"Added #{m.id}: {m.time} {days_text(m)} — {m.text}")

    @tool(
        "list_routine_reminders", "List the recurring care reminders.", {"type": "object", "properties": {}}
    )
    async def list_(args: dict[str, Any]) -> dict[str, Any]:
        return _text(svc.list_text())

    @tool(
        "remove_routine_reminder",
        "Delete a recurring care reminder by id.",
        {"type": "object", "properties": {"id": {"type": "integer"}}, "required": ["id"]},
    )
    async def remove(args: dict[str, Any]) -> dict[str, Any]:
        try:
            return _text("Removed." if svc.store.remove(int(args["id"])) else "No such routine.")
        except (KeyError, TypeError, ValueError):
            return _text("Error: id required.")

    @tool(
        "mark_routine_taken",
        "The user says they took it: mark the routine (id or text; empty = the only open one) as taken.",
        {"type": "object", "properties": {"ref": {"type": "string"}}},
    )
    async def taken(args: dict[str, Any]) -> dict[str, Any]:
        return _text(svc.take(str(args.get("ref") or "")))

    @tool(
        "care_log",
        "Taken/missed counts per routine for the last N days (weekly review).",
        {"type": "object", "properties": {"days": {"type": "integer"}}},
    )
    async def log(args: dict[str, Any]) -> dict[str, Any]:
        d = args.get("days")
        return _text(svc.log_text(d if isinstance(d, int) and 1 <= d <= 90 else 7))

    return create_sdk_mcp_server(name="care", tools=[add, list_, remove, taken, log]), list(NAMES)
