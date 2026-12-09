"""In-process MCP server "routines": the user's chat-defined recurring messages."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from claude_agent_sdk import McpSdkServerConfig, create_sdk_mcp_server, tool

from .schedule import parse_schedule
from .store import Routine, RoutineStore

NAMES = [f"mcp__routines__{n}" for n in ("add_routine", "list_routines", "remove_routine")]
MAX_INSTRUCTION = 1000


def _text(s: str) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": s}]}


def describe(r: Routine, now: datetime) -> str:
    nxt = parse_schedule(r.schedule).next_run(now)
    when = f"{nxt:%a %d.%m. %H:%M}" if nxt else "done"
    return f"#{r.id} {r.name} — {r.schedule} — next {when}"


def add_routine(store: RoutineStore, args: dict[str, Any]) -> str:
    name = " ".join(str(args.get("name", "")).split())[:80]
    instruction = str(args.get("instruction", "")).strip()[:MAX_INSTRUCTION]
    if not name or not instruction:
        return "Error: name and instruction are required."
    schedule = " ".join(str(args.get("schedule", "")).split())
    try:
        parsed = parse_schedule(schedule)
    except ValueError as e:
        return f"Error: {e}"
    now = datetime.now()
    if parsed.next_run(now) is None:
        return "Error: that schedule has no future run."
    channel = str(args.get("channel") or "").strip() or None
    r = store.add(name, schedule, instruction, channel, now)
    return f"Added routine #{r.id}. {describe(r, now)}"


def list_routines(store: RoutineStore) -> str:
    now = datetime.now()
    return "\n".join(describe(r, now) for r in store.list()) or "No routines."


def remove_routine(store: RoutineStore, args: dict[str, Any]) -> str:
    try:
        rid = int(str(args.get("id", "")).lstrip("#"))
    except ValueError:
        return "Error: id must be a number."
    return f"Removed #{rid}." if store.remove(rid) else f"Error: no routine #{rid}."


def create_routine_server(store: RoutineStore) -> tuple[McpSdkServerConfig, list[str]]:
    @tool(
        "add_routine",
        "Add a recurring message. schedule: 'daily HH:MM' | 'weekdays HH:MM' | 'weekends HH:MM' | "
        "'mon,wed,fri HH:MM' | 'once YYYY-MM-DD HH:MM'. instruction: what you should do/say then.",
        {
            "type": "object",
            "properties": {
                "name": {"type": "string"},
                "schedule": {"type": "string"},
                "instruction": {"type": "string"},
                "channel": {"type": "string", "description": "text channel name; default briefing channel"},
            },
            "required": ["name", "schedule", "instruction"],
        },
    )
    async def add(args: dict[str, Any]) -> dict[str, Any]:
        return _text(add_routine(store, args))

    @tool("list_routines", "List routines with next run.", {"type": "object", "properties": {}})
    async def lst(args: dict[str, Any]) -> dict[str, Any]:
        return _text(list_routines(store))

    @tool(
        "remove_routine",
        "Remove a routine.",
        {"type": "object", "properties": {"id": {"type": "integer"}}, "required": ["id"]},
    )
    async def rem(args: dict[str, Any]) -> dict[str, Any]:
        return _text(remove_routine(store, args))

    server = create_sdk_mcp_server(name="routines", tools=[add, lst, rem])
    return server, list(NAMES)
