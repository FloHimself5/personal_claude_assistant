"""MCP server "birthdays": upcoming birthdays, add a gift idea, list ideas."""

from __future__ import annotations

from typing import Any

from claude_agent_sdk import McpSdkServerConfig, create_sdk_mcp_server, tool

from .service import BirthdayService

NAMES = [f"mcp__birthdays__{n}" for n in ("birthdays_upcoming", "gift_idea_add", "gift_ideas_list")]
PROMPT = (
    "Birthdays come from the phone contacts (name + date only, kept locally). birthdays_upcoming(days) lists "
    'who is next; gift_idea_add(name, idea) saves an idea for a person ("gift idea for Sam: a pottery '
    'course"); gift_ideas_list(name) lists them. The reminders are automatic.'
)


def _text(s: str) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": s}]}


async def upcoming_text(svc: BirthdayService, days: int = 30) -> str:
    note = await svc.refresh()
    days = max(1, min(days, 366))
    items = svc.upcoming(days)
    if not items:
        head = f"{note}\n" if note and not svc.store.people() else ""
        return head + f"No birthdays in the next {days} days."
    lines = []
    for p, on, left in items:
        n = len(svc.store.gifts(p["name"]))
        lines.append(svc.line(p, on, left) + (f" - {n} gift idea(s)" if n else ""))
    return "\n".join(lines)


def create_birthdays_server(svc: BirthdayService) -> tuple[McpSdkServerConfig, list[str]]:
    S = {"type": "string"}

    @tool(
        "birthdays_upcoming",
        "Birthdays of the phone contacts in the next `days` (default 30) and how many gift ideas are saved.",
        {"type": "object", "properties": {"days": {"type": "integer"}}},
    )
    async def birthdays_upcoming(a: dict[str, Any]) -> dict[str, Any]:
        return _text(await upcoming_text(svc, int(a.get("days") or 30)))

    @tool(
        "gift_idea_add",
        "Save a gift idea for a person (kept locally; listed in their birthday reminder).",
        {"type": "object", "properties": {"name": S, "idea": S}, "required": ["name", "idea"]},
    )
    async def gift_idea_add(a: dict[str, Any]) -> dict[str, Any]:
        return _text(svc.add_gift(str(a.get("name", "")), str(a.get("idea", ""))))

    @tool(
        "gift_ideas_list",
        "The saved gift ideas for a person.",
        {"type": "object", "properties": {"name": S}, "required": ["name"]},
    )
    async def gift_ideas_list(a: dict[str, Any]) -> dict[str, Any]:
        return _text(await svc.ideas_text_full(str(a.get("name", ""))))

    server = create_sdk_mcp_server(
        name="birthdays", tools=[birthdays_upcoming, gift_idea_add, gift_ideas_list]
    )
    return server, list(NAMES)
