"""In-process MCP server "memory": tiny tools for long-term and daily notes, plus `recall` over the local
fact store (memory/store.py)."""

import logging
import re
from datetime import datetime
from pathlib import Path
from typing import Any

from claude_agent_sdk import McpSdkServerConfig, create_sdk_mcp_server, tool

from ..memory import topics
from ..memory.store import TIERS, Fact, FactStore, default_db, format_hits
from ..util import atomic

log = logging.getLogger(__name__)

MAX_LEN = 2000
MAX_NOTE_CHARS = 20_000
"""Most of one daily note `read_notes` puts into a turn (about 5k tokens); the rest is found with `recall`."""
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
    """Before the topic split: MEMORY.md; after it: memory/new-facts.md (folded in by the nightly upkeep)."""
    text = _clean(text, one_line=True)
    if not text:
        return "Error: empty text."
    if topics.migrated(ws):
        path = topics.path(ws, topics.PENDING)
        _append(path, f"# {topics.TITLES[topics.PENDING]}\n\n", f"{_ensure_nl(path)}- {text}\n")
        return "Saved to long-term memory."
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
    """Edit a long-term fact: MEMORY.md before the topic split, else the topic/profile files (a fact in
    both the profile and a topic file is changed in both; each file must hold it exactly once)."""
    old, new = _clean(old), _clean(new, one_line=True)
    hits = [(p, c) for p in topics.long_term_files(ws) if old and old in (c := topics.read(p))]
    if not hits or any(c.count(old) != 1 for _, c in hits):
        return "Error: old text not found or not unique; change nothing."
    for path, content in hits:
        if new == "":
            lines = content.splitlines(keepends=True)
            content = "".join(line for line in lines if old not in line)
        else:
            content = content.replace(old, new)
        atomic.write_text(path, content)
    if hits[0][0].name != topics.MEMORY_FILE:
        topics.write_index(ws)
    return f"Updated {', '.join(p.relative_to(ws).as_posix() for p, _ in hits)}."


NOTES_MAX_CHARS = 12_000
"""One answer of `read_notes`; a longer day comes in parts (`offset`), cut at a line end."""


def _part(text: str, offset: int) -> str:
    end = offset + NOTES_MAX_CHARS
    if end >= len(text):
        return text[offset:]
    cut = text.rfind("\n", offset, end) + 1
    end = cut if cut > offset else end
    return f"{text[offset:end]}[cut: {len(text)} characters in all; call read_notes with offset={end}]"


def read_daily(ws: Path, date_str: str, offset: int = 0) -> str:
    date_str = date_str.strip()
    if not _DATE_RE.match(date_str):
        return "Error: date must be YYYY-MM-DD."
    for path in (ws / "memory" / f"{date_str}.md", ws / "memory" / "archive" / f"{date_str}.md"):
        if path.is_file():
            text = path.read_text(encoding="utf-8")
            if len(text) <= MAX_NOTE_CHARS:
                return text
            head = text[:MAX_NOTE_CHARS].rsplit("\n", 1)[0]
            return (
                f"{head}\n… ({len(text) - len(head)} more characters not shown; use `recall` to search them)"
            )
    return f"No notes for {date_str}."


def recall(ws: Path, store: FactStore, query: str, limit: int = 8, tier: str | None = None) -> str:
    """Short matching snippets with date and source; the index is refreshed first (cheap: mtime check)."""
    query = query.strip()[:300]
    if not query:
        return "Error: empty query."
    if tier and tier not in TIERS:
        return f"Error: tier must be one of {', '.join(TIERS)}."
    try:
        store.sync(ws)
    except Exception:
        log.exception("fact store sync failed")
    hits = store.search(query, max(1, min(int(limit), 20)), tier or None)
    log.info("recall: %d hits", len(hits))
    return format_hits(hits)


def remember_fact(ws: Path, store: FactStore | None, text: str, long_term: bool, now: datetime) -> str:
    """The `remember` tool: write the note file and a fact row."""
    result = append_long_term(ws, text) if long_term else append_daily(ws, text, now)
    clean = _clean(text, one_line=True)
    if store is not None and clean and not result.startswith("Error"):
        try:
            tier, src = ("profile", "remember") if long_term else ("episodic", "remember")
            store.add(Fact(clean, src, f"{now:%Y-%m-%d}", tier, 1.0, "long_term" if long_term else ""))
        except Exception:
            log.exception("could not add fact row")
    return result


def append_daily_summary(ws: Path, summary: str, now: datetime) -> None:
    path = _daily_path(ws, now)
    block = f"\n## Conversation summary {now:%H:%M}\n{summary.strip()}\n"
    _append(path, f"# {now:%Y-%m-%d}\n\n", _ensure_nl(path) + block)


def _text(s: str) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": s}]}


def create_memory_server(
    ws: Path, extra_tools: list[Any] | None = None, store: FactStore | None = None
) -> tuple[McpSdkServerConfig, list[str]]:
    """extra_tools: more SdkMcpTools on this server (e.g. context_mute).
    store: the fact store (default: memory/facts.db in the workspace, opened on first use)."""
    held: list[FactStore] = [store] if store is not None else []

    def facts() -> FactStore:
        if not held:
            held.append(FactStore(default_db(ws)))
        return held[0]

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
        long_term = args.get("scope") == "long_term"
        return _text(remember_fact(ws, facts(), text, long_term, datetime.now().astimezone()))

    @tool(
        "update_memory",
        "Edit or delete a long-term memory entry (topic files / profile).",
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
        "Read a past daily note (also archived ones).",
        {
            "type": "object",
            "properties": {
                "date": {"type": "string", "description": "YYYY-MM-DD"},
                "offset": {"type": "integer", "description": "continue a long note from here"},
            },
            "required": ["date"],
        },
    )
    async def read_notes(args: dict[str, Any]) -> dict[str, Any]:
        try:
            offset = int(args.get("offset") or 0)
        except (TypeError, ValueError):
            offset = 0
        return _text(read_daily(ws, str(args.get("date", "")), offset))

    @tool(
        "recall",
        "Search all memory (notes, archive, topic files, summaries) by keywords; returns dated snippets.",
        {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Keywords, e.g. 'sister birthday'."},
                "limit": {"type": "integer", "description": "Max results (default 8)."},
                "tier": {"type": "string", "enum": list(TIERS)},
            },
            "required": ["query"],
        },
    )
    async def recall_tool(args: dict[str, Any]) -> dict[str, Any]:
        try:
            limit = int(args.get("limit") or 8)
        except (TypeError, ValueError):
            limit = 8
        return _text(recall(ws, facts(), str(args.get("query", "")), limit, args.get("tier") or None))

    extra = list(extra_tools or [])
    tools = [remember, update_memory_tool, read_notes, recall_tool, *extra]
    server = create_sdk_mcp_server(name="memory", tools=tools)
    names = ("remember", "update_memory", "read_notes", "recall", *(t.name for t in extra))
    return server, [f"mcp__memory__{n}" for n in names]
