"""Agent registry (agents.yaml) and resolution of a folder's own MCP servers."""

from __future__ import annotations

import fnmatch
import json
import logging
import os
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import AliasChoices, BaseModel, ConfigDict, Field, field_validator

from ..core.models import resolve_model

log = logging.getLogger(__name__)


Action = Literal["allow", "confirm", "deny"]
_PATH_KEYS = ("file_path", "path", "notebook_path")
_SEARCH_TOOLS = ("Glob", "Grep")
"""Without a path they search the working folder (the agent folder)."""


class Rule(BaseModel):
    tool: str
    """fnmatch glob on the tool name, e.g. ``mcp__mail__*``."""
    action: Action
    inside_folder: bool = False
    """Only match when the tool input's file_path/path/notebook_path is inside the agent folder."""
    commands: list[str] = Field(default_factory=list)
    """fnmatch globs on the input's ``command`` (Bash), e.g. ``./scripts/*``. A command with shell
    operators (``; & | ` $ < >``, newline) or ``..`` never matches, so it falls through to later rules."""
    paths: list[str] = Field(default_factory=list)
    """Globs on the resolved target path (input file_path/path/notebook_path; Glob: path + pattern).
    Relative globs are relative to the agent folder, ``~`` = home, ``**`` any depth, case-insensitive;
    ``dir/**`` also matches ``dir``. A call without a path never matches (falls through)."""
    modes: list[str] = Field(default_factory=list)
    """Only for jobs in one of these modes (empty = all jobs)."""

    @field_validator("commands", "paths", "modes", mode="before")
    @classmethod
    def _listify(cls, v: object) -> object:
        return [v] if isinstance(v, str) else v

    @property
    def conditional(self) -> bool:
        """True when the rule depends on the call (folder, command, path or mode)."""
        return bool(self.inside_folder or self.commands or self.paths or self.modes)


class ModeLimit(BaseModel):
    """Per-mode caps (override the agent's max_turns / max_budget_usd)."""

    max_budget_usd: float | None = Field(None, gt=0)
    max_turns: int | None = Field(None, ge=1)


class ItemAction(BaseModel):
    """A decision button on a report item card."""

    label: str
    mode: str | None = None
    goal: str | None = None
    """Task for a new delegation to the same agent, formatted with the item's keys (``{id}``).
    None = the click only acknowledges ("Saved for later")."""
    ack: str = ""
    """Text shown on the card after the click (default: label, or "Saved for later" without goal)."""
    agent: str | None = None
    """Agent the goal is delegated to (default: the agent whose report holds the item)."""
    auto: bool = False
    """Start the goal as soon as the result arrives (no button; the card says it started)."""
    filter: str | None = None
    """Only offer/run this action for items matching it, e.g. ``kind==invite``."""
    say: str | None = None
    """Instead of a goal: clicking sends this text (item keys filled) to Jarvis as the user's message."""
    context_exports: list[str] = Field(default_factory=list)
    """``agent.export`` names whose data is appended to the goal (see AgentCard.exports)."""


class ItemActions(BaseModel):
    """Turns REPORT ``items:`` into one card per item with decision buttons."""

    model_config = ConfigDict(populate_by_name=True)

    item_filter: str | None = Field(None, validation_alias=AliasChoices("item_filter", "filter"))
    """E.g. ``fit>=7`` or ``fit>=7 and remote=yes``; items failing it are only counted. With several
    sets (a list), each item goes to the first set whose filter it matches (e.g. ``type==job_mail``)."""
    item_title: str = Field("{title}", validation_alias=AliasChoices("item_title", "title"))
    item_lines: list[str] = Field(default_factory=list, validation_alias=AliasChoices("item_lines", "lines"))
    actions: list[ItemAction] = Field(default_factory=list)
    max_cards: int = Field(5, ge=1, le=10)

    @field_validator("item_lines", mode="before")
    @classmethod
    def _listify(cls, v: object) -> object:
        return [v] if isinstance(v, str) else v


class Attach(BaseModel):
    """Which REPORT ``file=`` items are attached to the result (always only files inside the agent folder)."""

    extensions: list[str] = Field(default_factory=lambda: ["pdf"])
    max_mb: float = Field(10, gt=0, le=25)
    max_files: int = Field(4, ge=1, le=4)

    @field_validator("extensions", mode="before")
    @classmethod
    def _norm(cls, v: object) -> object:
        v = [v] if isinstance(v, str) else v
        return [str(x).lower().lstrip(".") for x in v] if isinstance(v, list) else v


class Export(BaseModel):
    """Read-only named data an agent folder offers to Jarvis (a CSV inside the folder)."""

    file: str
    columns: list[str]
    where: str | None = None
    """Row filter like item filters, e.g. ``status!=rejected``."""
    label: str = ""
    """Heading in injected context (default ``agent.name``)."""
    max_rows: int = Field(40, ge=1, le=200)
    max_kb: int = Field(256, ge=1, le=2048)

    @field_validator("columns", mode="before")
    @classmethod
    def _cols(cls, v: object) -> object:
        v = [v] if isinstance(v, str) else v
        return [str(c).strip().lower() for c in v] if isinstance(v, list) else v


class AgentCard(BaseModel):
    """What Jarvis knows about an agent (rendered compactly into its prompt)."""

    does: str = ""
    typical_tasks: list[str] = Field(default_factory=list)
    needs: list[str] = Field(default_factory=list)
    """Context Jarvis should pass (e.g. "date range", "which labels")."""
    report_keys: list[str] = Field(default_factory=list)
    """Keys the agent should put in its REPORT counts line."""
    report_labels: dict[str, str] = Field(default_factory=dict)
    """Human labels for count keys on report cards, e.g. ``{junk_count: to trash}`` (default: key)."""
    item_actions: ItemActions | list[ItemActions] | None = None
    """One set, or several selected per item by their filter (e.g. ``type==job_mail``)."""
    exports: dict[str, Export] = Field(default_factory=dict)
    attach: Attach = Field(default_factory=Attach)
    result_actions: dict[str, list[ItemAction]] = Field(default_factory=dict)
    """Mode (``default`` = jobs without mode) -> buttons on the finished job's result card. Goals are
    formatted with the report's ``headline``/``status`` and item keys (first item that has the key)."""

    @field_validator("typical_tasks", "needs", "report_keys", mode="before")
    @classmethod
    def _listify(cls, v: object) -> object:
        return [v] if isinstance(v, str) else v


class AgentSpec(BaseModel):
    name: str = ""
    path: Path
    description: str = ""
    icon: str = ""
    """Emoji on report cards (default by name: mail 📬, job 💼, debug 🐞, else 🤖)."""
    label: str = ""
    """Display name on report cards (default: the name, capitalized)."""
    model: str | None = None
    models: dict[str, str] = Field(default_factory=dict)
    """Per-task models: mode -> model (e.g. ``{draft: claude-sonnet-5-6}``); delegate picks a mode."""
    tools: list[str] = Field(default_factory=list)
    """Built-in tools available to the agent."""
    rules: list[Rule] = Field(default_factory=list)
    """Per-tool-call rules, first match wins; no match = delegation.default_action."""
    disallowed_tools: list[str] = Field(default_factory=list)
    mcp_servers: list[str] | None = None
    """Names of the folder's own MCP servers to load. None = all of them."""
    max_turns: int | None = None
    max_budget_usd: float | None = None
    mode_limits: dict[str, ModeLimit] = Field(default_factory=dict)
    """Per-mode caps, e.g. ``{fix: {max_budget_usd: 2.0, max_turns: 60}}``."""
    skills: list[str] | Literal["all"] | None = Field(default_factory=list)
    card: AgentCard | None = None
    instructions: str = ""
    """Standing instructions added to every task brief (used by agents Jarvis creates)."""
    on_restart: Literal["rerun", "ask", "drop"] = "ask"
    """What a restart does with a job of this agent that was running: ``rerun`` (safe to repeat: continue
    its session, else start it again), ``ask`` (a card with Retry / Drop) or ``drop``."""

    @field_validator("path")
    @classmethod
    def _expand(cls, v: Path) -> Path:
        return v.expanduser()


def item_action_sets(spec: AgentSpec | None) -> list[ItemActions]:
    """The agent's item action sets (single-dict form = one set)."""
    if spec is None or spec.card is None or spec.card.item_actions is None:
        return []
    ia = spec.card.item_actions
    return [ia] if isinstance(ia, ItemActions) else list(ia)


def model_for(spec: AgentSpec, mode: str | None, aliases: Mapping[str, str] | None = None) -> str | None:
    """Full model ID of a job: its mode's model, else the agent's default (`aliases`: delegation.models)."""
    return resolve_model(spec.models.get(mode, spec.model) if mode else spec.model, aliases or {})


def _inside(spec: AgentSpec, tool_name: str, tool_input: dict[str, Any]) -> bool:
    """The call's target (absolute path wins over the folder; Glob without path = the folder) lies inside."""
    target = _target(spec, tool_name, tool_input)
    return target is not None and Path(target).is_relative_to(spec.path.expanduser().resolve())


def _target(spec: AgentSpec, tool_name: str, tool_input: dict[str, Any]) -> str | None:
    """Resolved path a call touches (Glob: its directory joined with its pattern; Glob/Grep without
    path: the agent folder), or None."""
    root = spec.path.expanduser().resolve()
    base: str | None = None
    for key in _PATH_KEYS:
        val = tool_input.get(key)
        if isinstance(val, str) and val:
            base = val
            break
    pattern = tool_input.get("pattern") if tool_name == "Glob" else None
    if base is None and tool_name not in _SEARCH_TOOLS:
        return None
    try:
        path = (root / os.path.expanduser(base or ".")).resolve()
        if isinstance(pattern, str) and pattern:
            path = path / os.path.expanduser(pattern)
        return os.path.normpath(str(path))
    except (OSError, ValueError):
        return None


def _abs_glob(spec: AgentSpec, pattern: str) -> str:
    """Absolute form of a rule glob; its literal prefix is resolved like targets (symlinks)."""
    p = Path(os.path.expanduser(pattern))
    if not p.is_absolute():
        p = spec.path.expanduser().resolve() / p
    parts = p.parts
    cut = next((i for i, part in enumerate(parts) if any(c in part for c in "*?[")), len(parts))
    try:
        prefix = Path(*parts[:cut]).resolve()
    except (OSError, ValueError):
        prefix = Path(*parts[:cut])
    return str(prefix.joinpath(*parts[cut:]))


def _glob_hit(target: str, pattern: str, sep: str = os.sep) -> bool:
    t, p = target.lower(), pattern.lower()
    if sep != "/":  # Windows paths: compare with forward slashes so the `/**` forms below apply there too
        t, p = t.replace(sep, "/"), p.replace(sep, "/")
    if fnmatch.fnmatchcase(t, p):
        return True
    if p.endswith("/**") and fnmatch.fnmatchcase(t, p[:-3]):
        return True
    return "/**/" in p and fnmatch.fnmatchcase(t, p.replace("/**/", "/", 1))


def _path_ok(spec: AgentSpec, rule: Rule, tool_name: str, tool_input: dict[str, Any]) -> bool:
    target = _target(spec, tool_name, tool_input)
    return target is not None and any(_glob_hit(target, _abs_glob(spec, g)) for g in rule.paths)


_SHELL_OPS = re.compile(r"[;&|`$<>\n\r]|\.\.")


def _command_ok(rule: Rule, tool_input: dict[str, Any]) -> bool:
    cmd = tool_input.get("command")
    if not isinstance(cmd, str) or _SHELL_OPS.search(cmd):
        return False
    cmd = cmd.strip()
    return any(fnmatch.fnmatchcase(cmd, p) for p in rule.commands)


def decide(
    spec: AgentSpec,
    tool_name: str,
    tool_input: dict[str, Any],
    default: Action = "confirm",
    mode: str | None = None,
) -> Action:
    """Action for one tool call: the first matching rule, else ``default``."""
    for rule in spec.rules:
        if not fnmatch.fnmatchcase(tool_name, rule.tool):
            continue
        if rule.modes and (mode or "") not in rule.modes:
            continue
        if rule.commands and not _command_ok(rule, tool_input):
            continue
        if rule.paths and not _path_ok(spec, rule, tool_name, tool_input):
            continue
        if not rule.inside_folder or _inside(spec, tool_name, tool_input):
            return rule.action
    return default


USER_DENIED_TOOLS = (
    "Bash",
    "BashOutput",
    "KillBash",
    "KillShell",
    "NotebookEdit",
    "mcp__*git*",
    "mcp__*repo*",
    "mcp__*shell*",
    "mcp__*terminal*",
    "mcp__*exec*",
    "mcp__*system*",
    "mcp__*docker*",
    "mcp__*ssh*",
)
"""Shell, code, repo and system tools: denied to sub-agents on a user instance (R13) before any rule,
unless ``delegation.user_enabled_tools`` enables them. Own-data, web and workspace file tools still ask."""


def user_denied(tool_name: str, enabled: list[str] | tuple[str, ...] = ()) -> bool:
    """True when a user instance must deny this tool (see USER_DENIED_TOOLS)."""
    name = tool_name.lower()
    if any(fnmatch.fnmatchcase(name, g.lower()) for g in enabled):
        return False
    return any(fnmatch.fnmatchcase(name, g.lower()) for g in USER_DENIED_TOOLS)


def user_denied_message(admin: str) -> str:
    return (
        f"Shell, code, repo and system tools are off on this Jarvis: ask {admin or 'the admin'} to enable it."
    )


def confirm_keywords(spec: AgentSpec) -> list[str]:
    """Verb stems of the agent's `confirm` tools (``mcp__mail__move_messages`` -> ``mov``)."""
    stems: list[str] = []
    for r in spec.rules:
        if r.action != "confirm":
            continue
        words = [w for w in re.split(r"[^a-z]+", r.tool.rsplit("__", 1)[-1].lower()) if len(w) >= 3]
        if words:
            verb = words[0]
            stems.append(verb[:-1] if verb.endswith("e") and len(verb) > 3 else verb)
    return stems


def format_rules(registry: dict[str, AgentSpec], default: Action) -> str:
    lines = [f"Default: {default}", "Jarvis: own tools (todos, memory, web) always allowed"]
    for name, spec in registry.items():
        lines.append(f"{name}:")
        for r in spec.rules:
            extra = (
                (" (inside folder)" if r.inside_folder else "")
                + (f" (commands: {', '.join(r.commands)})" if r.commands else "")
                + (f" (paths: {', '.join(r.paths)})" if r.paths else "")
                + (f" (modes: {', '.join(r.modes)})" if r.modes else "")
            )
            lines.append(f"  {r.action} {r.tool}{extra}")
        if not spec.rules:
            lines.append("  (no rules)")
    return "\n".join(lines)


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
