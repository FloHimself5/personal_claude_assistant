# ruff: noqa: E501
"""MCP server "lists": named checklists (packing list, films to watch, gift ideas). Local data; the tool result
is the only thing that reaches Claude. Deleting needs ``confirm=true`` after the user said yes. The shopping
list is not here (kitchen)."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from claude_agent_sdk import McpSdkServerConfig, create_sdk_mcp_server, tool

from .service import ListError, ListsService

NAMES = [
    f"mcp__lists__{n}"
    for n in (
        "lists_show",
        "list_create",
        "list_add",
        "list_remove_item",
        "list_tick",
        "list_rename",
        "list_archive",
        "list_delete",
        "list_share",
    )
]
PROMPT = (
    "The user keeps named checklists (packing list, films to watch, gift ideas, gym plan): lists_show (all, or "
    "one by name), list_create, list_add (items), list_tick (done true/false), list_remove_item, list_rename, "
    "list_archive, list_delete (ask the user first, then confirm=true), list_share (only when the user "
    "explicitly asks to share with their partner). The shopping list is separate: use the kitchen tools for it."
)


def _text(s: str) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": s}]}


def create_lists_server(svc: ListsService) -> tuple[McpSdkServerConfig, list[str]]:
    S = {"type": "string"}
    B = {"type": "boolean"}

    def guarded(fn: Callable[[dict[str, Any]], str]):
        async def run(a: dict[str, Any]) -> dict[str, Any]:
            try:
                return _text(fn(a))
            except ListError as e:
                return _text(f"Error: {e}")

        return run

    def ref(a: dict[str, Any]) -> str:
        name = str(a.get("list", "")).strip()
        r = svc.find(name)
        if r is None:
            raise ListError(f"No list called '{name}'. Existing: " + svc.render_all().replace("\n", "; "))
        return r

    def show(a: dict[str, Any]) -> str:
        return svc.render(ref(a)) if str(a.get("list", "")).strip() else svc.render_all()

    def create(a: dict[str, Any]) -> str:
        v = svc.create(str(a.get("name", "")), str(a.get("emoji", "")))
        return f"Created list '{v['name']}'."

    def add(a: dict[str, Any]) -> str:
        items = a.get("items") or ([a["item"]] if a.get("item") else [])
        added = svc.add(ref(a), [str(i) for i in items])
        return f"Added {len(added)}: " + ", ".join(i["text"] for i in added)

    def remove(a: dict[str, Any]) -> str:
        return f"Removed {svc.remove(ref(a), str(a.get('item', '')))}."

    def tick(a: dict[str, Any]) -> str:
        it = svc.tick(ref(a), str(a.get("item", "")), bool(a.get("done", True)))
        return f"{'Ticked' if it['done'] else 'Unticked'} {it['text']}."

    def rename(a: dict[str, Any]) -> str:
        v = svc.rename(ref(a), a.get("name"), a.get("emoji"))
        return f"List is now '{v['name']}'."

    def archive(a: dict[str, Any]) -> str:
        v = svc.archive(ref(a), bool(a.get("archived", True)))
        return f"{'Archived' if v['archived'] else 'Restored'} '{v['name']}'."

    def delete(a: dict[str, Any]) -> str:
        r = ref(a)
        v = svc.view(r)
        if not a.get("confirm"):
            return (
                f"Not deleted. '{v['name']}' has {v['count']} items. Ask the user to confirm, then call again "
                "with confirm=true."
            )
        return f"Deleted '{svc.delete(r)}'."

    def share(a: dict[str, Any]) -> str:
        if not svc.can_share:
            return "Error: sharing is not set up (no partner instance)."
        v = svc.set_shared(ref(a), bool(a.get("shared", True)))
        state = f"shared with {svc.partner() or 'the partner'}" if v["shared"] else "private"
        return f"'{v['name']}' is now {state}."

    def schema(required: list[str] | None = None, **props: Any) -> dict[str, Any]:
        return {"type": "object", "properties": props, "required": required or []}

    L = ["list"]
    tools = [
        tool(
            "lists_show",
            "One checklist by name, or all lists with counts when no name is given.",
            schema(list=S),
        )(guarded(show)),
        tool("list_create", "Create an empty checklist (optional emoji).", schema(["name"], name=S, emoji=S))(
            guarded(create)
        ),
        tool(
            "list_add",
            "Add one or several items to a checklist.",
            schema(L, list=S, item=S, items={"type": "array", "items": S}),
        )(guarded(add)),
        tool(
            "list_remove_item", "Remove an item from a checklist.", schema(["list", "item"], list=S, item=S)
        )(guarded(remove)),
        tool(
            "list_tick",
            "Tick (done=true, default) or untick an item.",
            schema(["list", "item"], list=S, item=S, done=B),
        )(guarded(tick)),
        tool("list_rename", "Rename a list or change its emoji.", schema(L, list=S, name=S, emoji=S))(
            guarded(rename)
        ),
        tool("list_archive", "Archive a list (archived=false restores it).", schema(L, list=S, archived=B))(
            guarded(archive)
        ),
        tool(
            "list_delete",
            "Delete a list and its items. Only with confirm=true, after the user said yes.",
            schema(L, list=S, confirm=B),
        )(guarded(delete)),
        tool(
            "list_share",
            "Share a list with the partner (shared=true) or make it private again (shared=false). Only when asked.",
            schema(L, list=S, shared=B),
        )(guarded(share)),
    ]
    server = create_sdk_mcp_server(name="lists", tools=tools)
    return server, list(NAMES)
