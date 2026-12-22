"""Model names: aliases (`opus`, `sonnet`) become full IDs here, never in the Claude Code CLI.

What an alias means in the CLI depends on the version bundled with the SDK. So every path that starts a model
run resolves the name first, with the alias table of the instance config.
"""

from __future__ import annotations

import re
from collections.abc import Mapping

DEFAULT_MODELS: dict[str, str] = {
    "haiku": "claude-haiku-5-5",
    "sonnet": "claude-sonnet-5-6",
    "opus": "claude-opus-5-6",
    "fable": "claude-fable-5-2",
}
"""The current generation per family: the config defaults, and the fallback for an alias no table names."""

_SUFFIX = re.compile(r"\[[^\]]*\]$")
"""A context-window suffix such as ``[1m]``."""
_ID = re.compile(r"^claude-([a-z]+)-(\d+)(?:-(\d{1,2})(?!\d))?")


def resolve_model(name: str | None, *tables: Mapping[str, str]) -> str | None:
    """The full model ID: the first table that knows the alias wins, then `DEFAULT_MODELS`. A full ID (or a
    name nobody knows) is returned as it is; None / empty = None (Claude Code's default model)."""
    name = (name or "").strip()
    if not name:
        return None
    suffix = m.group(0) if (m := _SUFFIX.search(name)) else ""
    alias = name[: len(name) - len(suffix)].lower()
    for table in (*tables, DEFAULT_MODELS):
        if full := table.get(alias):
            return full if full.endswith(suffix) else full + suffix
    return name


def parse_model(model: str | None) -> tuple[str, tuple[int, int]] | None:
    """``claude-sonnet-5-6`` -> ``("sonnet", (5, 6))``; None for other names."""
    m = _ID.match(model or "")
    return (m.group(1), (int(m.group(2)), int(m.group(3) or 0))) if m else None


def newer_default(model: str | None) -> str | None:
    """The default ID of the same family when `model` is an older generation than it, else None."""
    parsed = parse_model(model)
    current = DEFAULT_MODELS.get(parsed[0]) if parsed else None
    new = parse_model(current)
    return current if parsed and new and parsed[1] < new[1] else None
