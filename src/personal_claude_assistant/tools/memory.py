"""In-process MCP server "memory": tiny tools for long-term and daily notes."""

import re
from datetime import datetime
from pathlib import Path
from typing import Any

from claude_agent_sdk import McpSdkServerConfig, create_sdk_mcp_server, tool

MAX_LEN = 2000
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _clean(text: str, *, one_line: bool = False) -> str:
    text = text.strip()[:MAX_LEN]
    if one_line:
        text = " ".join(text.split())
    return text


def _append(path: Path, header: str, line: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        path.write_text(header, encoding="utf-8")
    with path.open("a", encoding="utf-8") as f:
        f.write(line)


def _ensure_nl(path: Path) -> str:
    return "" if not path.exists() or path.read_text(encoding="utf-8").endswith("\n") else "\n"


def _daily_path(ws: Path, now: datetime) -> Path:
    return ws / "memory" / f"{now:%Y-%m-%d}.md"


def append_long_term(ws: Path, text: str) -> str:
    text = _clean(text, one_line=True)
    if not text:
        return "Error: empty text."
    path = ws / "MEMORY.md"
    _append(path, "# Memory\n\n", f"{_ensure_nl(path)}- {text}\n")
    return "Saved to MEMORY.md."


def append_daily(ws: Path, text: str, now: datetime) -> str:
    text = _clean(text, one_line=True)
    if not text:
        return "Error: empty text."
    path = _daily_path(ws, now)
    _append(path, f"# {now:%Y-%m-%d}\n\n", f"{_ensure_nl(path)}- {now:%H:%M} {text}\n")
    return "Saved to today's notes."


def update_memory(ws: Path, old: str, new: str) -> str:
    old, new = _clean(old), _clean(new, one_line=True)
    path = ws / "MEMORY.md"
    content = path.read_text(encoding="utf-8") if path.exists() else ""
    if not old or content.count(old) != 1:
        return "Error: old text not found or not unique; change nothing."
    if new == "":
        lines = content.splitlines(keepends=True)
        content = "".join(line for line in lines if old not in line)
    else:
        content = content.replace(old, new)
    path.write_text(content, encoding="utf-8")
    return "Updated MEMORY.md."


def read_daily(ws: Path, date_str: str) -> str:
    date_str = date_str.strip()
    if not _DATE_RE.match(date_str):
        return "Error: date must be YYYY-MM-DD."
    path = ws / "memory" / f"{date_str}.md"
    if not path.is_file():
        return f"No notes for {date_str}."
    return path.read_text(encoding="utf-8")


def append_daily_summary(ws: Path, summary: str, now: datetime) -> None:
    path = _daily_path(ws, now)
    block = f"\n## Conversation summary {now:%H:%M}\n{summary.strip()}\n"
    _append(path, f"# {now:%Y-%m-%d}\n\n", _ensure_nl(path) + block)


def _text(s: str) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": s}]}


def create_memory_server(
    ws: Path, extra_tools: list[Any] | None = None
) -> tuple[McpSdkServerConfig, list[str]]:
    """extra_tools: more SdkMcpTools on this server (e.g. context_mute)."""

    @tool(
        "remember",
        "Save a note. long_term: lasting facts/preferences; today: events, decisions, follow-ups.",
        {
            "type": "object",
            "properties": {
                "text": {"type": "string", "description": "Note, one line."},
                "scope": {"type": "string", "enum": ["long_term", "today"]},
            },
            "required": ["text", "scope"],
        },
    )
    async def remember(args: dict[str, Any]) -> dict[str, Any]:
        text = str(args.get("text", ""))
        if args.get("scope") == "long_term":
            return _text(append_long_term(ws, text))
        return _text(append_daily(ws, text, datetime.now().astimezone()))

    @tool(
        "update_memory",
        "Edit or delete a MEMORY.md entry.",
        {
            "type": "object",
            "properties": {
                "old": {"type": "string", "description": "Unique existing text."},
                "new": {"type": "string", "description": "Replacement; empty deletes the line."},
            },
            "required": ["old", "new"],
        },
    )
    async def update_memory_tool(args: dict[str, Any]) -> dict[str, Any]:
        return _text(update_memory(ws, str(args.get("old", "")), str(args.get("new", ""))))

    @tool(
        "read_notes",
        "Read a past daily note.",
        {
            "type": "object",
            "properties": {"date": {"type": "string", "description": "YYYY-MM-DD"}},
            "required": ["date"],
        },
    )
    async def read_notes(args: dict[str, Any]) -> dict[str, Any]:
        return _text(read_daily(ws, str(args.get("date", ""))))

    extra = list(extra_tools or [])
    server = create_sdk_mcp_server(name="memory", tools=[remember, update_memory_tool, read_notes, *extra])
    names = ("remember", "update_memory", "read_notes", *(t.name for t in extra))
    return server, [f"mcp__memory__{n}" for n in names]
