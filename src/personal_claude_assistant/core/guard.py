"""PreToolUse hook that keeps the master agent's file tools inside its workspace."""

from __future__ import annotations

from pathlib import Path
from typing import Any

FILE_TOOLS = ("Read", "Write", "Edit", "MultiEdit", "Glob", "Grep", "NotebookEdit")
FILE_TOOLS_MATCHER = "|".join(FILE_TOOLS)
PATH_KEYS = ("file_path", "path", "notebook_path")


def is_inside(path: str, root: Path) -> bool:
    p = Path(path).expanduser()
    if not p.is_absolute():
        p = root / p
    try:
        p.resolve().relative_to(root.resolve())
        return True
    except ValueError:
        return False


def check_tool_input(tool_name: str, tool_input: dict[str, Any], root: Path) -> str | None:
    """Returns a denial reason, or None if the call is allowed."""
    if tool_name not in FILE_TOOLS:
        return None
    for key in PATH_KEYS:
        value = tool_input.get(key)
        if isinstance(value, str) and value and not is_inside(value, root):
            return f"{tool_name} is limited to the workspace ({root}); '{value}' is outside it."
    return None


def make_workspace_guard(root: Path):
    async def guard(input_data: dict[str, Any], tool_use_id: str | None, context: Any) -> dict[str, Any]:
        reason = check_tool_input(input_data.get("tool_name", ""), input_data.get("tool_input") or {}, root)
        if reason is None:
            return {}
        return {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "deny",
                "permissionDecisionReason": reason,
            }
        }

    return guard
