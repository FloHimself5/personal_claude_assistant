"""MCP server "ideas": save an idea for Jarvis or the app into this instance's ideas.md, list or search it."""

from __future__ import annotations

from typing import Any

from claude_agent_sdk import McpSdkServerConfig, create_sdk_mcp_server, tool

from .service import SAVED, IdeasService

NAMES = [f"mcp__ideas__{n}" for n in ("idea_add", "ideas_list")]


def _text(s: str) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": s}]}


def create_ideas_server(svc: IdeasService) -> tuple[McpSdkServerConfig, list[str]]:
    S = {"type": "string"}

    @tool(
        "idea_add",
        "Save an idea, wish or feature request for Jarvis or the app to the user's ideas list. Use it "
        'whenever they share one ("I\'d like Jarvis to...", "it would be nice if the app...", '
        '"Idee: ..."). Optional tag (app, kitchen, ...); source chat or voice. Then confirm with '
        f'"{SAVED}".',
        {"type": "object", "properties": {"text": S, "tag": S, "source": S}, "required": ["text"]},
    )
    async def idea_add(a: dict[str, Any]) -> dict[str, Any]:
        try:
            svc.add(str(a.get("text", "")), str(a.get("tag") or ""), str(a.get("source") or "chat"))
        except (ValueError, OSError, TimeoutError) as e:
            return _text(f"Error: {e}")
        return _text(f"{SAVED}.")

    @tool(
        "ideas_list",
        "The user's saved ideas for Jarvis or the app: the most recent N (default 10), or search by words.",
        {"type": "object", "properties": {"query": S, "limit": {"type": "integer"}}},
    )
    async def ideas_list(a: dict[str, Any]) -> dict[str, Any]:
        limit = max(1, min(int(a.get("limit") or 10), 50))
        return _text(svc.list_text(str(a.get("query") or ""), limit))

    server = create_sdk_mcp_server(name="ideas", tools=[idea_add, ideas_list])
    return server, list(NAMES)
