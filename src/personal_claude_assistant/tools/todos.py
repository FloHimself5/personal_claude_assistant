"""In-process MCP server "todos": add, list and update the user's todo list."""

from typing import Any

from claude_agent_sdk import McpSdkServerConfig, create_sdk_mcp_server, tool

from ..todos.format import format_compact
from ..todos.store import UNSET, TodoStore

_HORIZON = {"type": "string", "enum": ["short", "long"]}
_DUE = "YYYY-MM-DD[ HH:MM]"


def _text(s: str) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": s}]}


def add_todo(store: TodoStore, args: dict[str, Any]) -> str:
    try:
        t = store.add(str(args.get("text", "")), args.get("horizon") or "short", args.get("due"))
    except ValueError as e:
        return f"Error: {e}"
    return f"Added #{t.id}."


def list_todos(store: TodoStore, args: dict[str, Any]) -> str:
    status = args.get("status") or "open"
    if status not in ("open", "done", "all"):
        return "Error: status must be open, done or all."
    horizon = args.get("horizon") or None
    if horizon not in (None, "short", "long"):
        return "Error: horizon must be short or long."
    return format_compact(store.list(None if status == "all" else status, horizon))


def update_todo(store: TodoStore, args: dict[str, Any]) -> str:
    try:
        todo_id = int(args["id"])
        status = args.get("status")
        if status == "deleted":
            return f"Deleted #{todo_id}." if store.delete(todo_id) else f"Error: no todo #{todo_id}."
        t = store.update(
            todo_id,
            text=args.get("text"),
            horizon=args.get("horizon"),
            due=args["due"] if "due" in args and args["due"] is not None else UNSET,
            status=status,
        )
    except (ValueError, KeyError, TypeError) as e:
        return f"Error: {e}"
    return f"Updated #{t.id}." if t else f"Error: no todo #{todo_id}."


def create_todo_server(store: TodoStore) -> tuple[McpSdkServerConfig, list[str]]:
    @tool(
        "add_todo",
        "Add a todo. Resolve relative dates using the message timestamp.",
        {
            "type": "object",
            "properties": {
                "text": {"type": "string"},
                "horizon": {**_HORIZON, "default": "short"},
                "due": {"type": "string", "description": _DUE},
            },
            "required": ["text"],
        },
    )
    async def add(args: dict[str, Any]) -> dict[str, Any]:
        return _text(add_todo(store, args))

    @tool(
        "list_todos",
        "List todos.",
        {
            "type": "object",
            "properties": {
                "status": {"type": "string", "enum": ["open", "done", "all"], "default": "open"},
                "horizon": _HORIZON,
            },
        },
    )
    async def lst(args: dict[str, Any]) -> dict[str, Any]:
        return _text(list_todos(store, args))

    @tool(
        "update_todo",
        "Edit, complete or delete a todo.",
        {
            "type": "object",
            "properties": {
                "id": {"type": "integer"},
                "text": {"type": "string"},
                "horizon": _HORIZON,
                "due": {"type": "string", "description": f"{_DUE}; empty clears"},
                "status": {"type": "string", "enum": ["open", "done", "deleted"]},
            },
            "required": ["id"],
        },
    )
    async def upd(args: dict[str, Any]) -> dict[str, Any]:
        return _text(update_todo(store, args))

    server = create_sdk_mcp_server(name="todos", tools=[add, lst, upd])
    return server, [f"mcp__todos__{n}" for n in ("add_todo", "list_todos", "update_todo")]
