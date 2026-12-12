"""MCP server "devbridge" (admin instance only): dev_note and dev_status on the dev inbox file."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from claude_agent_sdk import McpSdkServerConfig, create_sdk_mcp_server, tool

from .store import KINDS, PRIORITIES, DevInbox, status_text

NAMES = [f"mcp__devbridge__{n}" for n in ("dev_note", "dev_status")]


def _text(s: str) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": s}]}


def create_devbridge_server(
    inbox: DevInbox, workspace: Path | str | None = None
) -> tuple[McpSdkServerConfig, list[str]]:
    S = {"type": "string"}

    @tool(
        "dev_note",
        "Leave a note for the developer (the Claude Code dev session) in the dev inbox: kind hint (an "
        "observation or wish), task (something to build, only done after the user confirms) or question. "
        "Priority low|normal|high. Never put secrets in it (they are masked). Only on the user's request "
        "or when they report a bug or wish for Jarvis itself.",
        {
            "type": "object",
            "properties": {
                "kind": {"type": "string", "enum": list(KINDS)},
                "text": S,
                "priority": {"type": "string", "enum": list(PRIORITIES)},
            },
            "required": ["kind", "text"],
        },
    )
    async def dev_note(a: dict[str, Any]) -> dict[str, Any]:
        try:
            e = inbox.add(str(a.get("kind", "")), str(a.get("text", "")), str(a.get("priority") or "normal"))
        except (ValueError, OSError, TimeoutError) as err:
            return _text(f"Error: {err}")
        return _text(f"Saved to the dev inbox ({e['kind']} {e['id']}).")

    @tool(
        "dev_status",
        "Open dev inbox entries with their status and the developer's answers, plus the first lines of the "
        "helper board when there is one.",
        {"type": "object", "properties": {}},
    )
    async def dev_status(a: dict[str, Any]) -> dict[str, Any]:
        return _text(status_text(inbox, workspace))

    server = create_sdk_mcp_server(name="devbridge", tools=[dev_note, dev_status])
    return server, list(NAMES)
