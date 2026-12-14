"""In-process MCP server "messages": send a message or a todo to another member Jarvis, list recent ones."""

from __future__ import annotations

from typing import Any

from claude_agent_sdk import McpSdkServerConfig, SdkMcpTool, create_sdk_mcp_server, tool

from .service import MessageService

TOOLS = ("send_message", "add_todo_for", "recent_messages")
NAMES = [f"mcp__messages__{n}" for n in TOOLS]
RECENT_DEFAULT = 10
RECENT_MAX = 50
"""Most messages `recent_messages` returns in one call (each can be up to 4000 characters)."""


def messages_prompt(svc: MessageService) -> str:
    return (
        "## Messages\nThe other Jarvis instances on this machine belong to: "
        f'{svc.others_text()}. To pass something on ("tell Bob…", "remind her at 6 to…") call '
        "`send_message` (optional `at` = local time for timed delivery). Messages you receive appear as "
        '"💬 From …" cards; when the user answers one ("tell him…", "answer her…"), find it with '
        "`recent_messages` and send with `reply_to` = its id. To put something on another person's todo list "
        '("add milk to Bob\'s todos") call `add_todo_for`; todos others add for this user carry '
        '"(from <person>)". '
        "The user can also type `/tell <name> <text>` or `/todo-for <name> <text>`."
    )


def _text(s: str) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": s}]}


def messages_tools(svc: MessageService) -> list[SdkMcpTool[Any]]:
    async def _send(args: dict[str, Any]) -> dict[str, Any]:
        reply_to = args.get("reply_to")
        try:
            _, confirmation = svc.send(
                str(args.get("to") or "").strip() or None,
                str(args.get("text") or ""),
                str(args.get("at") or "").strip() or None,
                int(reply_to) if reply_to not in (None, "") else None,
            )
        except (ValueError, LookupError) as e:
            return _text(f"Error: {e}")
        return _text(confirmation)

    async def _todo_for(args: dict[str, Any]) -> dict[str, Any]:
        try:
            _, confirmation = svc.add_todo_for(
                str(args.get("to") or ""),
                str(args.get("text") or ""),
                str(args.get("due") or "").strip() or None,
            )
        except (ValueError, LookupError) as e:
            return _text(f"Error: {e}")
        return _text(confirmation)

    async def _recent(args: dict[str, Any]) -> dict[str, Any]:
        try:
            limit = int(args.get("limit") or RECENT_DEFAULT)
        except (TypeError, ValueError):
            limit = RECENT_DEFAULT
        # A negative LIMIT means "all rows" to SQLite: keep the answer bounded.
        return _text(svc.recent_text(max(1, min(limit, RECENT_MAX))))

    send_desc = (
        f"Send a message to another person's Jarvis (members: {svc.others_text()}); it shows up there as "
        "a card. `to`: their name or instance name; `at`: ISO local time (e.g. 2026-01-31T18:00, or "
        "HH:MM) for timed delivery, omit = now; `reply_to`: id of the received message being answered "
        "(then `to` may be omitted)."
    )
    return [
        tool(
            "send_message",
            send_desc,
            {
                "type": "object",
                "properties": {
                    "to": {"type": "string"},
                    "text": {"type": "string"},
                    "at": {"type": "string"},
                    "reply_to": {"type": "integer"},
                },
                "required": ["text"],
            },
        )(_send),
        tool(
            "add_todo_for",
            f"Add a todo to another person's todo list (members: {svc.others_text()}); their Jarvis adds it "
            'marked "(from <you>)" and you get a ✓ line once it is on their list. `to`: their name or '
            "instance name; `due`: optional YYYY-MM-DD or YYYY-MM-DD HH:MM (local time).",
            {
                "type": "object",
                "properties": {
                    "to": {"type": "string"},
                    "text": {"type": "string"},
                    "due": {"type": "string"},
                },
                "required": ["to", "text"],
            },
        )(_todo_for),
        tool(
            "recent_messages",
            "Latest messages sent and received (newest first) with ids, sender/recipient and state.",
            {"type": "object", "properties": {"limit": {"type": "integer"}}},
        )(_recent),
    ]


def create_messages_server(svc: MessageService) -> tuple[McpSdkServerConfig, list[str]]:
    return create_sdk_mcp_server(name="messages", tools=messages_tools(svc)), list(NAMES)
