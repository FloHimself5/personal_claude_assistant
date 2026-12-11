"""In-process MCP server "library": keep, find and manage the user's files (copies of inbox files)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from claude_agent_sdk import McpSdkServerConfig, SdkMcpTool, create_sdk_mcp_server, tool

from ..library.store import CATEGORIES, UNSET, Entry, LibraryError, LibraryStore
from .agents import Choose

LIBRARY_PROMPT = """\
- File library (file_* tools): when the user sends a document worth keeping (PDF, thesis, letter, contract,
  receipt, important photo), file_save it from its inbox path with a clear title, category, tags and a short
  summary, then say in one line where it went. Casual images/screenshots only if asked or clearly important.
- When the user refers to a file ("my thesis", "the rental contract"), file_find first. Library ids can be
  passed to create_agent as files.
- file_write creates/appends/overwrites small text files (.md/.txt/.csv/.json); category "learning" is the
  language tutor's own folder for vocab lists, notes and progress. file_read reads them back.
- Never save secret-looking files (.env, keys, tokens); refuse.
- When the user asks for "my files" or the library as a whole, mention /files and the dashboard Files page.
"""

TOOL_NAMES = [
    "file_save",
    "file_find",
    "file_info",
    "file_list",
    "file_update",
    "file_delete",
    "file_write",
    "file_read",
]


def _text(s: str) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": s}]}


def inbox_file(inbox: Path, ref: str) -> Path:
    """A regular file directly in `inbox` (symlinks followed and re-checked); else LibraryError."""
    root = inbox.resolve()
    p = Path(ref.strip()).expanduser()
    p = (p if p.is_absolute() else root / p.name).resolve()
    if not p.is_relative_to(root) or not p.is_file():
        raise LibraryError(f"{ref}: only files from the inbox (data/inbox) can be saved.")
    return p


def _where(store: LibraryStore, e: Entry) -> str:
    return f"{store.root.name}/{e.path}"


def _info(store: LibraryStore, e: Entry) -> str:
    kb = max(1, e.size // 1024)
    lines = [
        e.line(),
        f"file: {_where(store, e)} ({e.filename}, {e.mime}, {kb} KB)",
    ]
    if e.summary:
        lines.append(f"summary: {e.summary}")
    return "\n".join(lines)


def _id(args: dict[str, Any]) -> int:
    try:
        return int(str(args.get("id", "")).lstrip("#"))
    except ValueError:
        raise LibraryError("Give a numeric id.") from None


def library_tools(store: LibraryStore, inbox: Path, choose: Choose | None = None) -> list[SdkMcpTool[Any]]:
    cat = {"type": "string", "description": f"e.g. {', '.join(CATEGORIES)} (free)"}
    tags = {"type": "array", "items": {"type": "string"}}

    @tool(
        "file_save",
        "Keep an inbox file in the library (copied; same content returns the existing entry).",
        {
            "type": "object",
            "properties": {
                "inbox_path": {"type": "string", "description": "data/inbox/... from the attachment"},
                "title": {"type": "string"},
                "category": cat,
                "tags": tags,
                "summary": {"type": "string", "description": "<=300 chars"},
                "source": {"type": "string", "description": "message id, if given"},
            },
            "required": ["inbox_path", "title", "category"],
        },
    )
    async def file_save(args: dict[str, Any]) -> dict[str, Any]:
        try:
            src = inbox_file(inbox, str(args.get("inbox_path") or ""))
            e, created = store.save(
                src,
                str(args.get("title") or ""),
                args.get("category"),
                args.get("tags"),
                str(args.get("summary") or ""),
                str(args["source"]) if args.get("source") else None,
            )
        except (LibraryError, OSError) as err:
            return _text(str(err))
        if not created:
            return _text(f"Already in the library: #{e.id} {e.title} at {_where(store, e)}")
        return _text(f"Saved #{e.id} at {_where(store, e)}")

    @tool(
        "file_find",
        "Search the library (title, tags, summary, filename); best matches, newest first.",
        {
            "type": "object",
            "properties": {"query": {"type": "string"}, "category": {"type": "string"}},
            "required": ["query"],
        },
    )
    async def file_find(args: dict[str, Any]) -> dict[str, Any]:
        hits = store.find(str(args.get("query") or ""), args.get("category") or None)
        return _text("\n".join(e.line() for e in hits) or "No matching files.")

    @tool(
        "file_info",
        "Details of a library file (path, size, summary).",
        {"type": "object", "properties": {"id": {"type": "integer"}}, "required": ["id"]},
    )
    async def file_info(args: dict[str, Any]) -> dict[str, Any]:
        try:
            e = store.get(_id(args))
        except LibraryError as err:
            return _text(str(err))
        return _text(_info(store, e) if e else "No such file.")

    @tool(
        "file_list",
        "Newest library files, optionally one category; without category also shows category counts.",
        {"type": "object", "properties": {"category": {"type": "string"}, "limit": {"type": "integer"}}},
    )
    async def file_list(args: dict[str, Any]) -> dict[str, Any]:
        category = args.get("category") or None
        entries = store.list(category, int(args.get("limit") or 20))
        text = "\n".join(e.line() for e in entries) or "The library is empty."
        if not category and entries:
            counts = ", ".join(f"{c} {n}" for c, n in store.categories().items())
            text = f"Categories: {counts}\n{text}"
        return _text(text)

    @tool(
        "file_update",
        "Change a library file's title, category (moves it), tags or summary.",
        {
            "type": "object",
            "properties": {
                "id": {"type": "integer"},
                "title": {"type": "string"},
                "category": cat,
                "tags": tags,
                "summary": {"type": "string"},
            },
            "required": ["id"],
        },
    )
    async def file_update(args: dict[str, Any]) -> dict[str, Any]:
        try:
            e = store.update(
                _id(args),
                args.get("title", UNSET),
                args.get("category", UNSET),
                args.get("tags", UNSET),
                args.get("summary", UNSET),
            )
        except (LibraryError, OSError) as err:
            return _text(str(err))
        return _text(f"Updated: {e.line()} at {_where(store, e)}")

    @tool(
        "file_delete",
        "Delete a library file (asks the user; kept in the trash for 30 days).",
        {"type": "object", "properties": {"id": {"type": "integer"}}, "required": ["id"]},
    )
    async def file_delete(args: dict[str, Any]) -> dict[str, Any]:
        try:
            e = store.get(_id(args))
        except LibraryError as err:
            return _text(str(err))
        if e is None:
            return _text("No such file.")
        if choose is None:
            return _text("Can't ask the user for confirmation in this chat; not deleted.")
        if await choose(f"Delete file **{e.title}** ({_where(store, e)})?", ["Delete", "Cancel"]) != "Delete":
            return _text("Not deleted.")
        try:
            store.delete(e.id)
        except (LibraryError, OSError) as err:
            return _text(str(err))
        return _text(f"Deleted #{e.id} (in the trash for 30 days).")

    @tool(
        "file_write",
        "Write a text file into the library (.md default, .txt, .csv, .json; max 200 KB) and index it. "
        'Category "learning" is the language tutor\'s own folder for vocab lists, grammar notes, story log '
        "and progress. mode: create (default; fails if it exists), append, or overwrite (old version kept "
        "30 days in the trash). No confirmation needed.",
        {
            "type": "object",
            "properties": {
                "category": cat,
                "name": {"type": "string", "description": "plain file name, e.g. vocab-food.md"},
                "content": {"type": "string"},
                "mode": {"type": "string", "enum": ["create", "overwrite", "append"]},
                "title": {"type": "string"},
                "tags": tags,
            },
            "required": ["category", "name", "content"],
        },
    )
    async def file_write(args: dict[str, Any]) -> dict[str, Any]:
        try:
            e, how = store.write_text(
                str(args.get("category") or ""),
                str(args.get("name") or ""),
                str(args.get("content") or ""),
                str(args.get("mode") or "create"),
                args.get("title"),
                args.get("tags"),
            )
        except (LibraryError, OSError) as err:
            return _text(str(err))
        return _text(f"{how.capitalize()} #{e.id} at {_where(store, e)} ({e.size} bytes)")

    @tool(
        "file_read",
        "Read a text library file (.md/.txt/.csv/.json) by id, or by category + name; refuses binary "
        'files. Use it for the tutor\'s notes in category "learning".',
        {
            "type": "object",
            "properties": {
                "id": {"type": "integer"},
                "category": cat,
                "name": {"type": "string"},
                "max_chars": {"type": "integer"},
            },
        },
    )
    async def file_read(args: dict[str, Any]) -> dict[str, Any]:
        try:
            if args.get("id") not in (None, ""):
                e = store.get(_id(args))
            else:
                e = store.find_text(str(args.get("category") or ""), str(args.get("name") or ""))
            if e is None:
                return _text("No such file.")
            return _text(store.read_text(e, int(args.get("max_chars") or 20000)))
        except (LibraryError, OSError, ValueError) as err:
            return _text(str(err))

    return [file_save, file_find, file_info, file_list, file_update, file_delete, file_write, file_read]


def create_library_server(
    store: LibraryStore, inbox: Path, choose: Choose | None = None
) -> tuple[McpSdkServerConfig, list[str]]:
    server = create_sdk_mcp_server(name="library", tools=library_tools(store, inbox, choose))
    return server, [f"mcp__library__{n}" for n in TOOL_NAMES]
