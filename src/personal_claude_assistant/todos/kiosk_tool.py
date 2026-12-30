"""MCP server "kiosk_todos": the only to-do tool a kiosk session gets. It says what the kiosk's screen shows
(`kiosk_view`), whatever the model asks for; the owner's `list_todos` is not on the kiosk's allow-list."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from typing import Any

from claude_agent_sdk import McpSdkServerConfig, create_sdk_mcp_server, tool

from .kiosk_view import kiosk_todos_text
from .store import TodoStore

ABOUT = (
    "The to-dos this shared display shows: household ones due today or overdue. Say only these. For any "
    "other to-do, say that this display does not show it."
)
WHOSE = " Lines may start with the name of the person whose to-do it is; keep the name when you say them."


def create_kiosk_todo_server(store: TodoStore) -> tuple[McpSdkServerConfig, list[str]]:
    """The person's own kiosk: their to-dos."""
    return _server(lambda: kiosk_todos_text(store.list("open"), datetime.now()), ABOUT)


def create_wall_todo_server(text: Callable[[], str]) -> tuple[McpSdkServerConfig, list[str]]:
    """The household's kiosk: everybody's (`wall.WallReader.text`)."""
    return _server(text, ABOUT + WHOSE)


def _server(text: Callable[[], str], about: str) -> tuple[McpSdkServerConfig, list[str]]:
    @tool("list_todos", about, {"type": "object", "properties": {}})
    async def lst(args: dict[str, Any]) -> dict[str, Any]:
        return {"content": [{"type": "text", "text": text()}]}

    return create_sdk_mcp_server(name="kiosk_todos", tools=[lst]), ["mcp__kiosk_todos__list_todos"]
