"""In-process MCP server "jokes": joke_add, joke_find, joke_random, joke_edit, joke_delete."""

from __future__ import annotations

from typing import Any

from claude_agent_sdk import McpSdkServerConfig, create_sdk_mcp_server, tool

from .service import JokeService, describe

NAMES = [f"mcp__jokes__joke_{n}" for n in ("add", "find", "random", "edit", "delete")]
JOKES_PROMPT = (
    "Inside jokes (shared household database): when the user says something is an inside joke now, "
    '"remember this as a joke between us", "merk dir den Insider" or similar, offer to save it and call '
    "joke_add (title = the punchline, story = how it started) once they agree. Use joke_find/joke_random "
    "only when asked. A line like [inside jokes that may fit ...] in a turn holds at most two relevant "
    "jokes: reference one only when it genuinely fits, as one light nod (a word, a callback, a wink), "
    "dry and subtle like a butler, never explained, never forced; "
    "never list or reveal the collection unprompted."
)


def _text(s: str) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": s}]}


def _tags(a: dict[str, Any]) -> list[str] | None:
    t = a.get("tags")
    return None if t is None else ([str(x) for x in t] if isinstance(t, list) else str(t).split(","))


def create_jokes_server(svc: JokeService) -> tuple[McpSdkServerConfig, list[str]]:
    S = {"type": "string"}
    TAGS = {"type": "array", "items": S}

    @tool(
        "joke_add",
        "Save an inside joke: title = punchline/catchphrase, optional story (how it started), tags, date "
        "(YYYY-MM-DD), people (who is in on it, free text). The other household members' Jarvis is told.",
        {
            "type": "object",
            "properties": {"title": S, "story": S, "tags": TAGS, "date": S, "people": S},
            "required": ["title"],
        },
    )
    async def joke_add(a: dict[str, Any]) -> dict[str, Any]:
        try:
            j = svc.add(
                str(a.get("title", "")),
                str(a.get("story", "")),
                _tags(a),
                a.get("date"),
                str(a.get("people", "")),
            )
        except ValueError as e:
            return _text(f"Error: {e}")
        return _text(f"Saved: {describe(j)}")

    @tool(
        "joke_find",
        "Search the inside jokes (title, story, tags). Returns up to 5.",
        {"type": "object", "properties": {"query": S}, "required": ["query"]},
    )
    async def joke_find(a: dict[str, Any]) -> dict[str, Any]:
        found = svc.find(str(a.get("query", "")))
        return _text("\n".join(describe(j) for j in found) if found else "No matching jokes.")

    @tool(
        "joke_random",
        "One random inside joke (optionally with a tag), preferring ones not used recently.",
        {"type": "object", "properties": {"tag": S}},
    )
    async def joke_random(a: dict[str, Any]) -> dict[str, Any]:
        j = svc.random(str(a.get("tag", "")))
        return _text(describe(j) if j else "No jokes yet.")

    @tool(
        "joke_edit",
        "Change an inside joke by id: any of title, story, tags, date, people.",
        {
            "type": "object",
            "properties": {
                "id": {"type": "integer"},
                "title": S,
                "story": S,
                "tags": TAGS,
                "date": S,
                "people": S,
            },
            "required": ["id"],
        },
    )
    async def joke_edit(a: dict[str, Any]) -> dict[str, Any]:
        fields = {k: a[k] for k in ("title", "story", "date", "people") if k in a}
        if "tags" in a:
            fields["tags"] = _tags(a)
        try:
            j = svc.edit(int(a["id"]), **fields)
        except (ValueError, LookupError, KeyError) as e:
            return _text(f"Error: {e}")
        return _text(f"Updated: {describe(j)}")

    @tool(
        "joke_delete",
        "Delete an inside joke by id for everyone. Ask the user first; confirm=true only after they agreed.",
        {
            "type": "object",
            "properties": {"id": {"type": "integer"}, "confirm": {"type": "boolean"}},
            "required": ["id"],
        },
    )
    async def joke_delete(a: dict[str, Any]) -> dict[str, Any]:
        jid = int(a.get("id", 0))
        j = svc.store.get(jid)
        if j is None:
            return _text(f"Error: no joke #{jid}")
        if a.get("confirm") is not True:
            return _text(f"Not deleted. Ask the user to confirm deleting: {describe(j, with_story=False)}")
        svc.delete(jid)
        return _text(f"Deleted #{jid}.")

    server = create_sdk_mcp_server(
        name="jokes", tools=[joke_add, joke_find, joke_random, joke_edit, joke_delete]
    )
    return server, list(NAMES)
