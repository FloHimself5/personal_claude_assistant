# ruff: noqa: E501
"""In-process MCP server "checkups": the checkups list from chat."""

from __future__ import annotations

from typing import Any

from claude_agent_sdk import McpSdkServerConfig, create_sdk_mcp_server, tool

from .service import CheckupService, interval_text

NAMES = [
    "mcp__checkups__list_checkups",
    "mcp__checkups__add_checkup",
    "mcp__checkups__checkup_done",
    "mcp__checkups__edit_checkup",
    "mcp__checkups__remove_checkup",
]
CHECKUPS_PROMPT = (
    'Checkups (doctor visits and long-interval things): "I was at the dentist today" -> checkup_done; '
    '"add a skin check every 2 years" -> add_checkup (typical: dentist 6-12 months, eye doctor 24, skin 12-24, '
    "GP check-up 24-36, tetanus booster 120, car inspection 24 with kind=other). When one is due soon Jarvis "
    'adds a todo "Book ... appointment" by itself. Everything stays local.'
)


def _text(s: str) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": s}]}


def create_checkups_server(svc: CheckupService) -> tuple[McpSdkServerConfig, list[str]]:
    @tool(
        "list_checkups",
        "List the checkups with last visit and due date.",
        {"type": "object", "properties": {}},
    )
    async def list_(args: dict[str, Any]) -> dict[str, Any]:
        return _text(svc.list_text())

    @tool(
        "add_checkup",
        "Add a recurring checkup (dentist, eye doctor, skin check, GP, vaccination booster, car inspection).",
        {
            "type": "object",
            "properties": {
                "name": {"type": "string"},
                "every_months": {"type": "integer", "description": "interval in months (2 years = 24)"},
                "last_done": {"type": "string", "description": "YYYY-MM-DD of the last visit, if known"},
                "kind": {"type": "string", "enum": ["health", "other"]},
                "match": {"type": "string", "description": "comma-separated calendar words for past visits"},
            },
            "required": ["name", "every_months"],
        },
    )
    async def add(args: dict[str, Any]) -> dict[str, Any]:
        try:
            c = svc.add(
                str(args.get("name", "")),
                int(args.get("every_months") or 0),
                args.get("last_done"),
                str(args.get("kind") or "health"),
                str(args.get("match") or ""),
            )
        except (ValueError, TypeError) as e:
            return _text(f"Error: {e}")
        return _text(
            f"Added #{c.id}: {c.name}, {interval_text(c.every_months)}, next due {c.next_due or 'unknown'}."
        )

    @tool(
        "checkup_done",
        "The user went to a checkup (id or name); date default today. The next due date moves on.",
        {
            "type": "object",
            "properties": {
                "ref": {"type": "string"},
                "date": {"type": "string", "description": "YYYY-MM-DD"},
            },
            "required": ["ref"],
        },
    )
    async def done(args: dict[str, Any]) -> dict[str, Any]:
        try:
            c = svc.done(str(args.get("ref", "")), args.get("date"))
        except (ValueError, LookupError) as e:
            return _text(f"Error: {e}")
        return _text(f"Noted: {c.name} done {c.last_done}, next due {c.next_due}.")

    @tool(
        "edit_checkup",
        "Change a checkup's name, interval, last visit or calendar words.",
        {
            "type": "object",
            "properties": {
                "ref": {"type": "string"},
                "name": {"type": "string"},
                "every_months": {"type": "integer"},
                "last_done": {"type": "string"},
                "match": {"type": "string"},
            },
            "required": ["ref"],
        },
    )
    async def edit(args: dict[str, Any]) -> dict[str, Any]:
        fields = {
            k: args[k] for k in ("name", "every_months", "last_done", "match") if args.get(k) is not None
        }
        try:
            c = svc.edit(str(args.get("ref", "")), **fields)
        except (ValueError, LookupError) as e:
            return _text(f"Error: {e}")
        return _text(
            f"Updated #{c.id}: {c.name}, {interval_text(c.every_months)}, next due {c.next_due or 'unknown'}."
        )

    @tool(
        "remove_checkup",
        "Delete a checkup from the list (id or name).",
        {"type": "object", "properties": {"ref": {"type": "string"}}, "required": ["ref"]},
    )
    async def remove(args: dict[str, Any]) -> dict[str, Any]:
        return _text("Removed." if svc.remove(str(args.get("ref", ""))) else "No such checkup.")

    return create_sdk_mcp_server(name="checkups", tools=[list_, add, done, edit, remove]), list(NAMES)
