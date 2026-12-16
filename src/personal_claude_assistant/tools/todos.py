"""In-process MCP server "todos": add, list and update the user's todo list."""

from datetime import datetime
from typing import Any

from claude_agent_sdk import McpSdkServerConfig, create_sdk_mcp_server, tool

from ..todos.format import format_card, format_compact
from ..todos.parse import parse_quick, parse_when
from ..todos.store import UNSET, TodoRejected, TodoStore

_HORIZON = {"type": "string", "enum": ["short", "long"]}
_DUE = "YYYY-MM-DD[ HH:MM]"
_EXTRA = {
    "project": {"type": "string", "description": "list name, free text"},
    "priority": {"type": "string", "enum": ["none", "low", "normal", "high"]},
    "repeat": {"type": "string", "enum": ["none", "daily", "weekly", "monthly", "weekdays"]},
    "remind_at": {"type": "string", "description": "YYYY-MM-DD HH:MM: one notification then"},
    "show_from": {
        "type": "string",
        "description": "snooze: hide the todo until then (YYYY-MM-DD[ HH:MM], tomorrow, next week)",
    },
}
SOURCE = "chat"
"""`source` tag of todos created through the chat tool (other creators pass their own)."""


LIST_CAP = 50
"""Most todo lines one `list_todos` call returns to the model."""


def _text(s: str) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": s}]}


def _show_from(value: Any) -> str | None:
    """A snooze given as a date or a phrase ("tomorrow", "next week") -> "YYYY-MM-DD[ HH:MM]"."""
    v = str(value).strip() if value is not None else ""
    if not v:
        return None
    if v[:4].isdigit():
        return v
    try:
        return parse_when(v, datetime.now())[0]
    except ValueError:
        raise ValueError("show_from: use YYYY-MM-DD, tomorrow or next week.") from None


def add_todo(store: TodoStore, args: dict[str, Any], source: str = SOURCE) -> str:
    try:
        text = str(args.get("text", ""))
        quick = args.get("quick")
        if quick:  # "buy milk tomorrow 18:00 !high every week #errands"
            p = parse_quick(text, datetime.now())
            text = p.pop("text")
            args = {**{k: v for k, v in p.items() if v not in (None, "none")}, **args}
        t, dup = store.add_checked(
            text,
            args.get("horizon") or "short",
            args.get("due"),
            args.get("project"),
            args.get("priority"),
            args.get("repeat"),
            args.get("remind_at"),
            source,
            args.get("kind"),
            _show_from(args.get("show_from")),
        )
    except TodoRejected as e:
        return f"Not added ({e.code}): {e}"
    except ValueError as e:
        return f"Error: {e}"
    return f"Already on the list as #{t.id}; nothing added." if dup else f"Added #{t.id}."


def list_todos(store: TodoStore, args: dict[str, Any]) -> str:
    status = args.get("status") or "open"
    if status not in ("open", "done", "all"):
        return "Error: status must be open, done or all."
    horizon = args.get("horizon") or None
    if horizon not in (None, "short", "long"):
        return "Error: horizon must be short or long."
    project = args.get("project") or None
    rows = store.list(None if status == "all" else status, horizon, project)
    if status == "open" and not horizon:
        return format_card(rows, datetime.now())[0].replace("No open todos.", "No todos.")
    if len(rows) <= LIST_CAP:
        return format_compact(rows, True)
    # done todos pile up over the years: keep the output bounded, open ones first, then the latest done
    open_rows = [t for t in rows if t.status == "open"]
    done_rows = sorted((t for t in rows if t.status != "open"), key=lambda t: t.done_at or "", reverse=True)
    shown = (open_rows + done_rows)[:LIST_CAP]
    return (
        f"{format_compact(shown, True)}\n… {len(rows) - len(shown)} more not shown "
        "(open first, then most recently done); narrow with project or horizon."
    )


def update_todo(store: TodoStore, args: dict[str, Any]) -> str:
    try:
        todo_id = int(args["id"])
        status = args.get("status")
        due: Any = args["due"] if "due" in args and args["due"] is not None else UNSET
        kind: Any = UNSET
        show_from: Any = _show_from(args["show_from"]) if args.get("show_from") is not None else UNSET
        if args.get(
            "reschedule"
        ):  # "tomorrow" / "next week" / "someday" / a date: moves due, clears a snooze
            due, kind = parse_when(str(args["reschedule"]), datetime.now())
            kind = kind or UNSET
            show_from = None
        archived = {"archived": True, "restored": False}.get(status or "")
        if archived is not None:
            status = None
        if status == "deleted":
            return f"Deleted #{todo_id}." if store.delete(todo_id) else f"Error: no todo #{todo_id}."
        t = store.update(
            todo_id,
            text=args.get("text"),
            horizon=args.get("horizon"),
            due=due,
            status=status,
            project=args["project"] if args.get("project") is not None else UNSET,
            priority=args.get("priority"),
            repeat=args.get("repeat"),
            remind_at=args["remind_at"] if args.get("remind_at") is not None else UNSET,
            kind=kind,
            show_from=show_from,
            archived=archived,
        )
    except (ValueError, KeyError, TypeError) as e:
        return f"Error: {e}"
    if not t:
        return f"Error: no todo #{todo_id}."
    nxt = store.last_spawned
    return f"Updated #{t.id}." + (f" Next #{nxt.id} due {nxt.due}." if nxt else "")


def create_todo_server(store: TodoStore) -> tuple[McpSdkServerConfig, list[str]]:
    @tool(
        "add_todo",
        "Add a todo for something the user has to do. Resolve relative dates using the message timestamp, or "
        'set quick=true to let the text carry them ("buy milk tomorrow 18:00 !high every week #errands"). '
        "Never add system errors (use investigate), ideas or wishes (use idea_add), test steps or facts to "
        "remember (use remember): those are refused. An open todo with the same text is reused, not "
        'duplicated. "someday" or "next week" in the text is understood.',
        {
            "type": "object",
            "properties": {
                "text": {"type": "string"},
                "horizon": {**_HORIZON, "default": "short"},
                "due": {"type": "string", "description": _DUE},
                "quick": {"type": "boolean", "description": "parse date/priority/repeat/#project from text"},
                **_EXTRA,
            },
            "required": ["text"],
        },
    )
    async def add(args: dict[str, Any]) -> dict[str, Any]:
        return _text(add_todo(store, args))

    @tool(
        "list_todos",
        "List todos. Open ones come as a compact focus card (top 3 + count).",
        {
            "type": "object",
            "properties": {
                "status": {"type": "string", "enum": ["open", "done", "all"], "default": "open"},
                "horizon": _HORIZON,
                "project": {"type": "string"},
            },
        },
    )
    async def lst(args: dict[str, Any]) -> dict[str, Any]:
        return _text(list_todos(store, args))

    @tool(
        "update_todo",
        "Edit, complete, snooze, reschedule, archive or delete a todo. reschedule: tomorrow | next week | "
        "someday | a weekday | YYYY-MM-DD (moves the due date); show_from hides it until then.",
        {
            "type": "object",
            "properties": {
                "id": {"type": "integer"},
                "text": {"type": "string"},
                "horizon": _HORIZON,
                "due": {"type": "string", "description": f"{_DUE}; empty clears"},
                "status": {"type": "string", "enum": ["open", "done", "archived", "restored", "deleted"]},
                "reschedule": {"type": "string", "description": "tomorrow, next week, someday, YYYY-MM-DD"},
                **_EXTRA,
            },
            "required": ["id"],
        },
    )
    async def upd(args: dict[str, Any]) -> dict[str, Any]:
        return _text(update_todo(store, args))

    server = create_sdk_mcp_server(name="todos", tools=[add, lst, upd])
    return server, [f"mcp__todos__{n}" for n in ("add_todo", "list_todos", "update_todo")]
