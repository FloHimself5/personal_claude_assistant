"""Agents Jarvis creates on request, kept in data/agents_dynamic.yaml and merged into the registry."""

from __future__ import annotations

import logging
import re
import shutil
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

import yaml

from ..media.documents import pdf_reading_note, write_pdf_texts
from .registry import AgentSpec, Rule

log = logging.getLogger(__name__)

NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,31}$")
READ_TOOLS = ["Read", "Glob", "Grep"]
EDIT_TOOLS = ["Edit", "Write"]
WEB_TOOLS = ["WebSearch", "WebFetch"]
DAY = 86400.0


class AgentSetupError(ValueError):
    """A create_agent request that can't be satisfied (message is shown to Jarvis)."""


@dataclass
class Limits:
    models: dict[str, str]
    roots: list[Path]
    repo_dir: Path
    data_dir: Path
    max_turns: dict[str, int] = field(default_factory=dict)
    max_budget_usd: dict[str, float] = field(default_factory=dict)
    expire_days: float = 7
    max_files: int = 10
    max_file_mb: float = 25
    max_total_mb: float = 60
    library: Callable[[str], Path | None] | None = None
    """Resolves a library id or library path to its file (None = not in the library)."""


@dataclass
class AgentRequest:
    """A validated create_agent call, shown to the user before anything exists."""

    name: str
    purpose: str
    instructions: str
    model_alias: str
    model: str
    folder: Path
    managed: bool
    """True = folder is data/agents/<name>/, created on confirm."""
    access: Literal["read", "edit"]
    web: bool
    files: list[Path]
    persist: bool

    def card(self) -> str:
        files = ", ".join(f.name for f in self.files) or "none"
        where = f"new folder data/agents/{self.name}/" if self.managed else str(self.folder)
        tools = "read" + (" + edit" if self.access == "edit" else "") + (" + web (asks)" if self.web else "")
        return (
            f"Create agent **{self.name}**?\n"
            f"Purpose: {self.purpose}\nModel: {self.model_alias} ({self.model})\n"
            f"Folder: {where}\nAccess: {tools}\nFiles: {files}\n"
            f"Persist: {'yes' if self.persist else 'no (expires after a week unused)'}"
        )


def preset(access: str, web: bool) -> tuple[list[str], list[Rule]]:
    """Built-in tools and rules: file tools only inside the folder, web asks, everything else denied.

    The catch-all is a glob on purpose: a plain-name deny rule would remove the tool entirely."""
    tools = list(READ_TOOLS) + (list(EDIT_TOOLS) if access == "edit" else [])
    rules = [Rule(tool=t, action="allow", inside_folder=True) for t in tools]
    if web:
        tools += WEB_TOOLS
        rules += [Rule(tool=t, action="confirm") for t in WEB_TOOLS]
    rules.append(Rule(tool="*", action="deny"))
    return tools, rules


def _overlaps(a: Path, b: Path) -> bool:
    return a.is_relative_to(b) or b.is_relative_to(a)


def check_folder(folder: str, lim: Limits) -> Path:
    """Resolve `folder` (symlinks followed) and require it inside a root, away from the assistant."""
    try:
        path = Path(folder).expanduser().resolve(strict=True)
    except (OSError, RuntimeError):
        raise AgentSetupError(f"Folder {folder} does not exist.") from None
    if not path.is_dir():
        raise AgentSetupError(f"{folder} is not a folder.")
    roots = [r.expanduser().resolve() for r in lim.roots]
    if not any(path.is_relative_to(r) for r in roots):
        raise AgentSetupError(f"Folder must be inside: {', '.join(str(r) for r in lim.roots)}.")
    for off in (lim.repo_dir, lim.data_dir):
        if _overlaps(path, off.expanduser().resolve()):
            raise AgentSetupError("That folder overlaps the assistant's own files; pick another.")
    return path


def _source_file(f: str, inbox: Path, lim: Limits) -> Path:
    """An inbox file (data/inbox) or, when a library is set, a library id / library path."""
    p = Path(f).expanduser()
    p = (p if p.is_absolute() else inbox / p.name).resolve()
    if p.is_relative_to(inbox) and p.is_file():
        return p
    if lim.library is not None and (lib := lim.library(f)) is not None:
        return lib
    where = "the inbox (data/inbox) or the library (id or path)" if lim.library else "the inbox (data/inbox)"
    raise AgentSetupError(f"{f}: only files from {where} can be given.")


def check_files(files: list[str], lim: Limits) -> list[Path]:
    """Inbox or library files only, regular files, within count and size caps."""
    inbox = (lim.data_dir / "inbox").resolve()
    out: list[Path] = []
    total = 0
    if len(files) > lim.max_files:
        raise AgentSetupError(f"At most {lim.max_files} files.")
    for f in files:
        p = _source_file(f, inbox, lim)
        if p in out:
            continue
        size = p.stat().st_size
        if size > lim.max_file_mb * 1024 * 1024:
            raise AgentSetupError(f"{p.name} is larger than {lim.max_file_mb:g} MB.")
        total += size
        out.append(p)
    if total > lim.max_total_mb * 1024 * 1024:
        raise AgentSetupError(f"Files together exceed {lim.max_total_mb:g} MB.")
    return out


class DynamicAgents:
    """Created agents: kept in `path` (YAML) and live in the shared `registry` dict."""

    def __init__(
        self,
        path: Path,
        registry: dict[str, AgentSpec],
        limits: Limits,
        on_change: Callable[[], None] | None = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.path = path
        self.registry = registry
        self.lim = limits
        self.on_change = on_change
        self.clock = clock
        self.meta: dict[str, dict[str, Any]] = {}
        """name -> {created, last_used, persist, managed}."""

    @property
    def agents_dir(self) -> Path:
        return self.lim.data_dir / "agents"

    # ---- persistence ------------------------------------------------------

    def load(self) -> None:
        """Merge stored agents into the registry (static agents.yaml entries win), then prune."""
        if not self.path.exists():
            return
        try:
            raw = yaml.safe_load(self.path.read_text(encoding="utf-8")) or {}
        except (OSError, yaml.YAMLError):
            log.exception("could not read %s", self.path)
            return
        for name, entry in (raw.get("agents") or {}).items():
            if name in self.registry:
                log.warning("created agent '%s' clashes with agents.yaml; skipped", name)
                continue
            try:
                meta = dict(entry.pop("meta", {}) or {})
                spec = AgentSpec.model_validate({**entry, "name": str(name)})
            except Exception:
                log.exception("bad created agent '%s'; skipped", name)
                continue
            if not spec.path.is_dir():
                log.warning("created agent '%s': folder gone; skipped", name)
                continue
            self.registry[spec.name] = spec
            self.meta[spec.name] = meta
        self.prune()

    def save(self) -> None:
        agents = {}
        for name, meta in self.meta.items():
            spec = self.registry.get(name)
            if spec is None:
                continue
            data = spec.model_dump(mode="json", exclude={"name"}, exclude_defaults=True)
            data["path"] = str(spec.path)
            agents[name] = {**data, "meta": meta}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(
            yaml.safe_dump({"agents": agents}, sort_keys=False, allow_unicode=True), encoding="utf-8"
        )
        tmp.replace(self.path)

    def _changed(self) -> None:
        self.save()
        if self.on_change is not None:
            self.on_change()

    # ---- create / remove ----------------------------------------------------

    def validate(self, args: dict[str, Any]) -> AgentRequest:
        name = str(args.get("name") or "").strip().lower()
        if not NAME_RE.match(name):
            raise AgentSetupError("Name: 2-32 chars, lowercase letters, digits, - or _.")
        if name in self.registry:
            kind = "a created agent" if name in self.meta else "an agent from agents.yaml"
            raise AgentSetupError(f"'{name}' is already {kind}; choose another name.")
        alias = str(args.get("model") or "").strip().lower()
        if alias not in self.lim.models:
            raise AgentSetupError(f"Model must be one of: {', '.join(self.lim.models)}.")
        access = str(args.get("access") or "read")
        if access not in ("read", "edit"):
            raise AgentSetupError("access must be read or edit.")
        purpose = str(args.get("purpose") or "").strip()
        if not purpose:
            raise AgentSetupError("Give a purpose.")
        files = [str(f) for f in args.get("files") or []]
        folder_arg = str(args.get("folder") or "").strip()
        if folder_arg:
            folder, managed = check_folder(folder_arg, self.lim), False
            if files:
                raise AgentSetupError("files only apply without a folder (they are copied into a new one).")
        else:
            folder, managed = self.agents_dir / name, True
            if folder.exists():
                raise AgentSetupError(f"data/agents/{name} already exists; choose another name.")
        return AgentRequest(
            name=name,
            purpose=purpose,
            instructions=str(args.get("instructions") or "").strip(),
            model_alias=alias,
            model=self.lim.models[alias],
            folder=folder,
            managed=managed,
            access=access,  # type: ignore[arg-type]
            web=bool(args.get("web")),
            files=check_files(files, self.lim),
            persist=bool(args.get("persist")),
        )

    def create(self, req: AgentRequest) -> AgentSpec:
        """Register a confirmed request (copies inbox files into a managed folder)."""
        if req.name in self.registry:
            raise AgentSetupError(f"'{req.name}' already exists.")
        if req.managed:
            req.folder.mkdir(parents=True, exist_ok=False)
            for f in req.files:
                dest = req.folder / f.name
                if dest.exists():  # same name from inbox and library
                    dest = req.folder / f"{f.stem}-{len(list(req.folder.iterdir()))}{f.suffix}"
                shutil.copy2(f, dest)
        pdf_note = pdf_reading_note(*write_pdf_texts(req.folder)) if req.managed and req.files else ""
        tools, rules = preset(req.access, req.web)
        where = f"Work only inside {req.folder}; pass absolute paths in it."
        if pdf_note:
            where += "\n" + pdf_note
        spec = AgentSpec(
            name=req.name,
            path=req.folder,
            description=req.purpose,
            model=req.model_alias,  # resolved at each run, so a new generation applies at once
            tools=tools,
            rules=rules,
            mcp_servers=[],
            skills=[],
            max_turns=self.lim.max_turns.get(req.model_alias),
            max_budget_usd=self.lim.max_budget_usd.get(req.model_alias),
            instructions=f"{req.instructions}\n{where}".strip(),
        )
        now = self.clock()
        self.registry[spec.name] = spec
        self.meta[spec.name] = {
            "created": now,
            "last_used": now,
            "persist": req.persist,
            "managed": req.managed,
        }
        self._changed()
        return spec

    def remove(self, name: str) -> bool:
        if name not in self.meta:
            return False
        meta = self.meta.pop(name)
        spec = self.registry.pop(name, None)
        if meta.get("managed") and spec is not None:
            folder = spec.path.resolve()
            if folder.is_relative_to(self.agents_dir.resolve()) and folder != self.agents_dir.resolve():
                shutil.rmtree(folder, ignore_errors=True)
        self._changed()
        return True

    def touch(self, name: str) -> None:
        if name in self.meta:
            self.meta[name]["last_used"] = self.clock()
            self.save()

    def prune(self) -> list[str]:
        """Remove non-persistent agents unused for `expire_days`."""
        cutoff = self.clock() - self.lim.expire_days * DAY
        old = [
            n
            for n, m in self.meta.items()
            if not m.get("persist") and float(m.get("last_used") or m.get("created") or 0) < cutoff
        ]
        for n in old:
            self.remove(n)
        return old

    def is_dynamic(self, name: str) -> bool:
        return name in self.meta

    def describe(self) -> str:
        if not self.registry:
            return "No agents."
        lines = []
        for name, spec in self.registry.items():
            if name in self.meta:
                m = self.meta[name]
                days = (self.clock() - float(m.get("last_used") or 0)) / DAY
                keep = (
                    "persistent"
                    if m.get("persist")
                    else f"expires {self.lim.expire_days - days:.0f}d after last use"
                )
                lines.append(f"- {name} (created, {spec.model}, {keep}): {spec.description}")
            else:
                lines.append(f"- {name} (agents.yaml): {spec.description}")
        return "\n".join(lines)
