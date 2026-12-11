"""MCP server "notes": add a note, search notes + journal, read a journal day. Local data; the tool result is
the only thing that reaches Claude, and only when the user asks about their notes."""

from __future__ import annotations

from typing import Any

from claude_agent_sdk import McpSdkServerConfig, create_sdk_mcp_server, tool

from .service import NotesService, snippet

NAMES = [f"mcp__notes__{n}" for n in ("notes_search", "note_add", "journal_day")]
PROMPT = (
    'Personal notes and a daily journal line are kept locally. For "what did I note about X" call '
    "notes_search(query); note_add(text) saves a note (#tags allowed); journal_day(date) reads one day."
)


def _text(s: str) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": s}]}


def create_notes_server(svc: NotesService) -> tuple[McpSdkServerConfig, list[str]]:
    S = {"type": "string"}

    @tool(
        "notes_search",
        "Full-text search over the user's own notes and journal (local): 'what did I note about X'.",
        {"type": "object", "properties": {"query": S, "limit": {"type": "integer"}}, "required": ["query"]},
    )
    async def notes_search(a: dict[str, Any]) -> dict[str, Any]:
        limit = max(1, min(int(a.get("limit") or 8), 20))
        return _text(svc.search_text(str(a.get("query", "")), limit))

    @tool(
        "note_add",
        "Save a quick note for the user (local). #tags in the text become tags.",
        {"type": "object", "properties": {"text": S}, "required": ["text"]},
    )
    async def note_add(a: dict[str, Any]) -> dict[str, Any]:
        text = str(a.get("text", "")).strip()
        if not text:
            return _text("Error: empty note.")
        return _text(f"Saved note #{svc.add(text).id}.")

    @tool(
        "journal_day",
        "The journal entry of one day (YYYY-MM-DD).",
        {"type": "object", "properties": {"date": S}, "required": ["date"]},
    )
    async def journal_day(a: dict[str, Any]) -> dict[str, Any]:
        n = svc.store.journal(str(a.get("date", "")).strip())
        return _text(snippet(n, 2000) if n else "No journal entry for that day.")

    server = create_sdk_mcp_server(name="notes", tools=[notes_search, note_add, journal_day])
    return server, list(NAMES)
