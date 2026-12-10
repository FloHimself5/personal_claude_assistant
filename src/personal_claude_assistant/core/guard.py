"""PreToolUse hook that keeps the master agent's file tools inside its workspace."""

from __future__ import annotations

from collections.abc import Iterable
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


def is_extra(path: str, root: Path, extra: Iterable[Path]) -> bool:
    """True when ``path`` (symlinks resolved) is exactly one of the allow-listed ``extra`` paths."""
    p = Path(path).expanduser()
    if not p.is_absolute():
        p = root / p
    real = p.resolve()
    return any(real == Path(e).expanduser().resolve() for e in extra)


def is_allowed(path: str, root: Path, extra: Iterable[Path] = ()) -> bool:
    return is_inside(path, root) or is_extra(path, root, extra)


def check_tool_input(
    tool_name: str, tool_input: dict[str, Any], root: Path, extra: Iterable[Path] = ()
) -> str | None:
    """Returns a denial reason, or None if the call is allowed. ``extra``: single files outside the
    workspace that are allowed too (e.g. the shared ideas file of an ``ideas`` share point member)."""
    if tool_name not in FILE_TOOLS:
        return None
    extra = tuple(extra)
    for key in PATH_KEYS:
        value = tool_input.get(key)
        if isinstance(value, str) and value and not is_allowed(value, root, extra):
            return f"{tool_name} is limited to the workspace ({root}); '{value}' is outside it."
    return None


def make_workspace_guard(root: Path, extra: Iterable[Path] = ()):
    extra = tuple(extra)

    async def guard(input_data: dict[str, Any], tool_use_id: str | None, context: Any) -> dict[str, Any]:
        tool_input = input_data.get("tool_input") or {}
        reason = check_tool_input(input_data.get("tool_name", ""), tool_input, root, extra)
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
