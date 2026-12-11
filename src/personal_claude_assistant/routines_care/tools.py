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
    "mcp__care__track_medication_supply",
    "mcp__care__medication_refilled",
]
CARE_PROMPT = (
    'Care reminders: a recurring medication/routine reminder ("remind me daily at 8 to take vitamin D") → '
    "add_routine_reminder; weekly review → care_log (search them). Pack size and units on hand "
    '("my vitamin D has 90 tablets") → track_medication_supply, a new pack arrived → medication_refilled; '
    "Jarvis then notes the refill itself ~7 days before it runs out. Everything stays local."
)


def _text(s: str) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": s}]}


def create_care_server(svc: CareService) -> tuple[McpSdkServerConfig, list[str]]:
    @tool(
        "add_routine_reminder",
        "Add a recurring medication/routine reminder (24 h time). Each pings with a Taken button, follows up "
        "once after ~30 min, then stops.",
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

    @tool(
        "track_medication_supply",
        "Track the stock of a routine (id or text): pack size, units per dose, units on hand (default full "
        "pack), whether it needs a prescription. Jarvis estimates the run-out from the schedule and adds a "
        "refill to the shopping list (and a todo for a prescription) about a week before.",
        {
            "type": "object",
            "properties": {
                "ref": {"type": "string"},
                "pack_size": {"type": "integer"},
                "per_dose": {"type": "number"},
                "on_hand": {"type": "number"},
                "needs_rx": {"type": "boolean"},
            },
            "required": ["ref", "pack_size"],
        },
    )
    async def supply(args: dict[str, Any]) -> dict[str, Any]:
        try:
            m = svc.set_pack(
                str(args.get("ref", "")),
                int(args.get("pack_size") or 0),
                float(args.get("per_dose") or 1.0),
                None if args.get("on_hand") is None else float(args["on_hand"]),
                args.get("needs_rx"),
            )
        except (ValueError, TypeError) as e:
            return _text(f"Error: {e}")
        return _text(f"Tracking {m.text}:{svc.supply_text(m)}")

    @tool(
        "medication_refilled",
        "A new pack of a tracked routine arrived (id or text; packs default 1): adds it to the stock.",
        {
            "type": "object",
            "properties": {"ref": {"type": "string"}, "packs": {"type": "number"}},
            "required": ["ref"],
        },
    )
    async def refilled(args: dict[str, Any]) -> dict[str, Any]:
        try:
            m = svc.refilled(str(args.get("ref", "")), float(args.get("packs") or 1.0))
        except (ValueError, TypeError) as e:
            return _text(f"Error: {e}")
        return _text(f"{m.text}:{svc.supply_text(m)}")

    return create_sdk_mcp_server(name="care", tools=[add, list_, remove, taken, log, supply, refilled]), list(
        NAMES
    )
