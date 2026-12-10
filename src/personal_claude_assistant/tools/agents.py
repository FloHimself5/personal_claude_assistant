"""create_agent / list_agents / remove_agent: one-off helper agents, confirmed by the user via buttons."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import Any

from claude_agent_sdk import SdkMcpTool, tool

from ..core.interfaces import Channel
from ..delegation.dynamic import AgentSetupError, DynamicAgents

Choose = Callable[[str, list[str]], Awaitable[str | None]]
"""Show text with buttons; returns the clicked label, or None on timeout."""

CONFIRM_TIMEOUT = 600.0
TOOL_NAMES = ["create_agent", "list_agents", "remove_agent"]


def button_choose(channel: Channel, chat_id: str, timeout: float = CONFIRM_TIMEOUT) -> Choose:
    async def ask(text: str, options: list[str]) -> str | None:
        fut: asyncio.Future[str] = asyncio.get_running_loop().create_future()

        async def on_choice(label: str) -> None:
            if not fut.done():
                fut.set_result(label)

        await channel.ask_buttons(chat_id, text, options, on_choice, timeout=timeout)
        try:
            return await asyncio.wait_for(fut, timeout)
        except TimeoutError:
            return None

    return ask


def _text(s: str) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": s}]}


def create_agent_tools(dynamic: DynamicAgents, choose: Choose | None) -> list[SdkMcpTool[Any]]:
    models = list(dynamic.lim.models)

    @tool(
        "create_agent",
        "Set up a specialised helper agent (asks the user with buttons first), then use delegate. "
        "Without folder, a new folder is made and the given inbox/library files are copied into it.",
        {
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "short id, e.g. thesis-proofreader"},
                "purpose": {"type": "string", "description": "one line: what it does"},
                "instructions": {"type": "string", "description": "the user's criteria / how to work"},
                "model": {"type": "string", "enum": models},
                "folder": {"type": "string", "description": "existing folder to work in (optional)"},
                "access": {"type": "string", "enum": ["read", "edit"]},
                "files": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "inbox files (data/inbox/...) or library ids/paths to copy (no folder)",
                },
                "web": {"type": "boolean", "description": "allow web search/fetch (each call asks)"},
                "persist": {"type": "boolean", "description": "keep beyond a week unused"},
            },
            "required": ["name", "purpose", "model"],
        },
    )
    async def create_agent(args: dict[str, Any]) -> dict[str, Any]:
        dynamic.prune()
        try:
            req = dynamic.validate(args)
        except AgentSetupError as e:
            return _text(str(e))
        if choose is None:
            return _text("Can't ask the user for confirmation in this chat; agent not created.")
        answer = await choose(req.card(), ["Create", "Cancel"])
        if answer != "Create":
            return _text("Not created (cancelled)." if answer else "Not created (no answer).")
        try:
            spec = dynamic.create(req)
        except (AgentSetupError, OSError) as e:
            return _text(f"Could not create: {e}")
        return _text(f"Created agent '{spec.name}' ({spec.model}) in {spec.path}. Now use delegate.")

    @tool("list_agents", "List all agents, including ones you created.", {"type": "object", "properties": {}})
    async def list_agents(args: dict[str, Any]) -> dict[str, Any]:
        dynamic.prune()
        return _text(dynamic.describe())

    @tool(
        "remove_agent",
        "Remove an agent you created (asks the user first).",
        {"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"]},
    )
    async def remove_agent(args: dict[str, Any]) -> dict[str, Any]:
        name = str(args.get("name") or "").strip()
        if not dynamic.is_dynamic(name):
            return _text(f"'{name}' is not an agent you created; only those can be removed.")
        if choose is None:
            return _text("Can't ask the user for confirmation in this chat; not removed.")
        if await choose(f"Remove agent **{name}**?", ["Remove", "Cancel"]) != "Remove":
            return _text("Not removed.")
        dynamic.remove(name)
        return _text(f"Removed '{name}'.")

    return [create_agent, list_agents, remove_agent]
