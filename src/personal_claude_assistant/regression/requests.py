"""The request set (`regression/requests.yaml`) and the expected-tool matching."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

IGNORED = {"ToolSearch"}


@dataclass(frozen=True)
class Request:
    text: str
    expect: tuple[str, ...] = ()
    """Each entry: a tool name or ``a|b`` alternatives; all entries must be satisfied. Empty = no tool."""
    roles: tuple[str, ...] = ()
    """Instance roles that run it (empty = all)."""


@dataclass
class Outcome:
    text: str
    tools: list[str] = field(default_factory=list)
    """Chosen tools in call order, short names (no ``mcp__server__``), ToolSearch included."""
    ok: bool = True
    error: str = ""

    @property
    def key(self) -> tuple[str, ...]:
        return tuple(t for t in self.tools if t not in IGNORED)


def short(name: str) -> str:
    return name.rsplit("__", 1)[-1]


def load_requests(path: Path, role: str = "admin", limit: int = 20) -> list[Request]:
    data: Any = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    out: list[Request] = []
    for item in data.get("requests", []):
        if not isinstance(item, dict) or not str(item.get("text", "")).strip():
            continue
        roles = tuple(item.get("instances") or ())
        if roles and role not in roles:
            continue
        out.append(Request(str(item["text"]).strip(), tuple(map(str, item.get("expect") or ())), roles))
    return out[:limit]


def meets(req: Request, chosen: tuple[str, ...]) -> bool:
    if not req.expect:
        return not chosen
    return all(any(alt in chosen for alt in e.split("|")) for e in req.expect)
