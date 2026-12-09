"""Agent registry (agents.yaml) and resolution of a folder's own MCP servers."""

from __future__ import annotations

import fnmatch
import json
import logging
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, Field, field_validator

log = logging.getLogger(__name__)


class AgentSpec(BaseModel):
    name: str = ""
    path: Path
    description: str = ""
    model: str | None = None
    tools: list[str] = Field(default_factory=list)
    """Built-in tools available to the agent."""
    allowed_tools: list[str] = Field(default_factory=list)
    """Auto-allowed without asking; MCP patterns like ``mcp__server__*`` are fine."""
    disallowed_tools: list[str] = Field(default_factory=list)
    mcp_servers: list[str] | None = None
    """Names of the folder's own MCP servers to load. None = all of them."""
    permission_mode: str = "default"
    changes_things: bool = True
    """Whether starting this agent needs user confirmation."""
    max_turns: int | None = None
    max_budget_usd: float | None = None
    skills: list[str] | Literal["all"] | None = Field(default_factory=list)

    @field_validator("path")
    @classmethod
    def _expand(cls, v: Path) -> Path:
        return v.expanduser()


def load_registry(path: Path) -> dict[str, AgentSpec]:
    path = Path(path).expanduser()
    if not path.exists():
        log.warning("agent registry %s not found; no delegation targets", path)
        return {}
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    entries = raw.get("agents", raw) if isinstance(raw, dict) else {}
    result: dict[str, AgentSpec] = {}
    for name, data in entries.items():
        spec = AgentSpec.model_validate({**(data or {}), "name": str(name)})
        if not spec.path.is_dir():
            raise ValueError(f"agent '{name}': path {spec.path} is not a directory")
        result[spec.name] = spec
    return result


def _read_json(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _servers(data: Any) -> dict[str, dict[str, Any]]:
    if not isinstance(data, dict):
        return {}
    return {str(k): v for k, v in data.items() if isinstance(v, dict)}


def resolve_mcp_servers(spec: AgentSpec, claude_json_path: Path | None = None) -> dict[str, dict[str, Any]]:
    """The agent's own servers: project ``.mcp.json`` + local-scope entry of ``~/.claude.json``.

    Local scope wins on name clashes. Never log the returned values (env may hold secrets).
    """
    if claude_json_path is None:
        claude_json_path = Path.home() / ".claude.json"
    folder = spec.path.expanduser()
    servers = _servers(_read_json(folder / ".mcp.json").get("mcpServers"))
    projects = _read_json(claude_json_path).get("projects")
    if isinstance(projects, dict):
        keys = {str(folder), str(folder.resolve())}
        for key in keys:
            entry = projects.get(key)
            if isinstance(entry, dict):
                servers.update(_servers(entry.get("mcpServers")))
    if spec.mcp_servers is not None:
        servers = {
            n: c for n, c in servers.items() if any(fnmatch.fnmatchcase(n, p) for p in spec.mcp_servers)
        }
    return servers
