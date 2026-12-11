"""Tool search: keep a small core set of MCP tools in every request, defer the rest.

How it works (verified against the bundled Claude Code CLI 2.1.x of claude_agent_sdk):

- ``ENABLE_TOOL_SEARCH`` (``true`` | ``auto`` | ``auto:N``) in the CLI's env turns tool search on. ``true``
  also overrides the CLI's "this conversation ran without ToolSearch" hold-off for resumed sessions.
- The built-in ``ToolSearch`` tool must be in ``tools`` and ``allowed_tools``; without it nothing is deferred.
- In-process SDK servers (``create_sdk_mcp_server``) are listed like any MCP server, so their tools are
  deferred too. A tool whose ``tools/list`` entry carries ``_meta["anthropic/alwaysLoad"] = True`` is always
  loaded. The SDK's ``@tool`` helper cannot set that key, so ``mark_always_load`` wraps the server's
  ``tools/list`` handler (public mcp ``Server.get_request_handler``/``add_request_handler``) to add it.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable
from typing import Any, Literal

log = logging.getLogger(__name__)

ToolSearchMode = Literal["on", "auto", "off"]
ALWAYS_LOAD = "anthropic/alwaysLoad"
TOOL_SEARCH = "ToolSearch"

DEFAULT_CORE_TOOLS: tuple[str, ...] = (
    "delegate",
    "task_status",
    "task_result",
    "add_todo",
    "list_todos",
    "remember",
    "recall",
    "add_routine",
    "journey",
    "music_play",
    "music_control",
    "light_set",
    "calendar_list",
    "send_message",
    "file_find",
    "learn_start",
)
"""Tool names (without ``mcp__server__``) always loaded; absent ones are ignored."""

TOOL_SEARCH_PROMPT = """\
- Tools: only the common ones are loaded up front. The others (named in the feature notes) are found with
  ToolSearch (keywords, or `select:<tool name>`) and then called; search before saying you can't do something.
"""
"""System prompt fragment while tool search is on."""

_MARK_ATTR = "_jarvis_always_load"


def search_env(mode: ToolSearchMode) -> dict[str, str]:
    """Env for the CLI process; tool search off = the CLI's standard mode."""
    return {"on": {"ENABLE_TOOL_SEARCH": "true"}, "auto": {"ENABLE_TOOL_SEARCH": "auto"}}.get(
        mode, {"ENABLE_TOOL_SEARCH": "false"}
    )


def short_name(full: str) -> str:
    """``mcp__server__tool`` -> ``tool``; other names unchanged."""
    return full.split("__", 2)[2] if full.startswith("mcp__") and full.count("__") >= 2 else full


def mark_always_load(server: Any, core: Iterable[str]) -> bool:
    """Make the listed tools of an SDK server config always loaded. Idempotent; False if not possible."""
    inst = server.get("instance") if isinstance(server, dict) else None
    getter = getattr(inst, "get_request_handler", None)
    if getter is None:
        return False
    names = set(core)
    current = getattr(inst, _MARK_ATTR, None)
    if current is not None:
        current.clear()
        current.update(names)
        return True
    entry = getter("tools/list")
    if entry is None:
        return False
    original = entry.handler
    marked: set[str] = names

    async def on_list_tools(ctx: Any, params: Any) -> Any:
        result = await original(ctx, params)
        result.tools = [
            t.model_copy(update={"meta": {**(t.meta or {}), ALWAYS_LOAD: True}}) if t.name in marked else t
            for t in result.tools
        ]
        return result

    inst.add_request_handler("tools/list", entry.params_type, on_list_tools)
    setattr(inst, _MARK_ATTR, marked)
    return True
