"""Model names: aliases (`opus`, `sonnet`) become full IDs here, never in the Claude Code CLI.

What an alias means in the CLI depends on the version bundled with the SDK. So every path that starts a model
run resolves the name first, with the alias table of the instance config.
"""

from __future__ import annotations

import re
from collections.abc import Iterator, Mapping
from typing import Any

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


def same_model(a: str | None, b: str | None) -> bool:
    """Same family and generation; a date or context suffix makes no difference."""
    pa, pb = parse_model(a), parse_model(b)
    return pa == pb if pa and pb else a == b


class Answered:
    """Which model really answered a run: feed every SDK message to `see`, then read `model`.

    The last main-thread assistant message counts. `ResultMessage.model_usage` is only the fallback: it also
    lists the CLI's small helper calls and, in a resumed session, models of earlier turns."""

    def __init__(self) -> None:
        self._last: str | None = None
        self._usage: dict[str, Any] = {}

    def see(self, msg: Any) -> None:
        model = getattr(msg, "model", None)
        if isinstance(model, str) and parse_model(model) and getattr(msg, "parent_tool_use_id", None) is None:
            self._last = model
        if isinstance(usage := getattr(msg, "model_usage", None), dict):
            self._usage = usage

    @property
    def model(self) -> str | None:
        if self._last or not self._usage:
            return self._last
        return max(self._usage, key=lambda m: (self._usage[m] or {}).get("outputTokens") or 0)


def model_names(value: Any, path: str = "") -> Iterator[tuple[str, str]]:
    """(path, ID) of every full model ID among the values of a dumped config (keys are not looked at)."""
    if isinstance(value, Mapping):
        for k, v in value.items():
            yield from model_names(v, f"{path}.{k}" if path else str(k))
    elif isinstance(value, str) and parse_model(value):
        yield path, value


def outdated_models(settings: Any, registry: Mapping[str, Any] | None = None) -> list[str]:
    """``where: old ID (now new ID)`` for each place of the config that names an older generation."""
    found = list(model_names(settings.model_dump(mode="json")))
    for name, spec in (registry or {}).items():
        found += model_names({"model": spec.model, "models": spec.models}, f"agents.{name}")
    return [f"{path}: {m} (now {new})" for path, m in found if (new := newer_default(m))]
