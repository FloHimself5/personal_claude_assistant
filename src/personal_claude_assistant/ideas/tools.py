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
        "Save an idea, wish, feature request or annoyance for Jarvis or the app to the ideas list. Use "
        'it whenever they share an idea ("I\'d like Jarvis to...", "it would be nice if the app...", '
        '"Idee: ...") and also when something annoys them, is confusing, broken or slow ("that is '
        'annoying", "this doesn\'t work well", "das nervt"): then use tag "annoyance". Optional tag '
        f'(app, kitchen, ...); source chat or voice. Then confirm with "{SAVED}".',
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
        "The saved ideas and annoyances for Jarvis or the app, each with its author in [brackets]: the most "
        'recent N (default 10), or search by words (a tag such as "annoyance" or a name works too).',
        {"type": "object", "properties": {"query": S, "limit": {"type": "integer"}}},
    )
    async def ideas_list(a: dict[str, Any]) -> dict[str, Any]:
        limit = max(1, min(int(a.get("limit") or 10), 50))
        return _text(svc.list_text(str(a.get("query") or ""), limit))

    server = create_sdk_mcp_server(name="ideas", tools=[idea_add, ideas_list])
    return server, list(NAMES)
