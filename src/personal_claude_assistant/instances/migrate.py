"""Move a classic repo-root Jarvis (config.yaml, agents.yaml, .env, data/, workspace/) into
``<root>/instances/<name>/``. ``scripts/migrate_to_instance.py`` is the command line; dry run by default.

Symlinks inside the moved folders are kept; a relative one that would break (it points outside the moved
set) or an absolute one into the moved set is rewritten. Absolute paths into the repo inside the moved
YAML files are only listed, for the operator to fix."""

from __future__ import annotations

import os
import shutil
import sqlite3
import tarfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from .home import instance_dir
from .registry import FIRST_PORT, Instance, find, upsert

MOVED = ("config.yaml", "agents.yaml", ".env", "data", "workspace")
YAML_FILES = ("config.yaml", "agents.yaml")


@dataclass
class LinkFix:
    link: Path
    """Path of the symlink after the move."""
    old_target: str
    new_target: str


@dataclass
class Plan:
    repo: Path
    name: str
    root: Path
    dest: Path
    items: list[str] = field(default_factory=list)
    link_fixes: list[LinkFix] = field(default_factory=list)
    yaml_paths: list[str] = field(default_factory=list)
    finder_link: Path | None = None
    finder_target: Path | None = None
    port: int = FIRST_PORT
    problems: list[str] = field(default_factory=list)

    def lines(self) -> list[str]:
        out = [f"Migrate {self.repo} -> {self.dest}"]
        out += [f"  move {i}" for i in self.items]
        out += [f"  relink {f.link}: {f.old_target} -> {f.new_target}" for f in self.link_fixes]
        if self.finder_link:
            out.append(f"  re-point Finder link {self.finder_link} -> {self.finder_target}")
        out.append(f"  registry {self.root / 'instances.yaml'}: {self.name} on port {self.port}")
        if self.yaml_paths:
            out.append("Paths in the moved YAML files that point into the repo (fix by hand if needed):")
            out += [f"  {p}" for p in self.yaml_paths]
        out += [f"PROBLEM: {p}" for p in self.problems]
        return out


def _inside(path: Path, base: Path) -> bool:
    try:
        path.relative_to(base)
        return True
    except ValueError:
        return False


def _links(top: Path):
    if top.is_symlink():
        yield top
        return
    if not top.is_dir():
        return
    for dirpath, dirnames, filenames in os.walk(top):  # followlinks=False: symlinked dirs land in dirnames
        for n in dirnames + filenames:
            p = Path(dirpath) / n
            if p.is_symlink():
                yield p


def _strings(node: Any, key: str = ""):
    if isinstance(node, dict):
        for k, v in node.items():
            yield from _strings(v, f"{key}.{k}" if key else str(k))
    elif isinstance(node, list):
        for i, v in enumerate(node):
            yield from _strings(v, f"{key}[{i}]")
    elif isinstance(node, str):
        yield key, node


def _repo_paths(repo: Path, file: Path) -> list[str]:
    try:
        raw = yaml.safe_load(file.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as e:
        return [f"{file.name}: unreadable ({type(e).__name__})"]
    out = []
    for key, value in _strings(raw):
        v = value.strip()
        if not v or "://" in v or "\n" in v or not ("/" in v or v.startswith("~")):
            continue
        p = Path(v).expanduser()
        if p.is_absolute():
            if _inside(Path(os.path.normpath(p)), repo):  # not resolved: a symlink into data/ is fine
                out.append(f"{file.name}: {key} = {v}")
        elif p.parts and p.parts[0] not in MOVED and p.parts[0] not in ("~", "..") and (repo / p).exists():
            out.append(f"{file.name}: {key} = {v} (relative; would now resolve in the instance folder)")
    return out


def plan(repo: Path, name: str, root: Path) -> Plan:
    repo = repo.resolve()
    dest = instance_dir(name, root)
    pl = Plan(repo=repo, name=name, root=root, dest=dest)
    pl.items = [i for i in MOVED if (repo / i).exists() or (repo / i).is_symlink()]
    if "config.yaml" not in pl.items:
        pl.problems.append(f"{repo / 'config.yaml'} not found: nothing to migrate")
    for i in pl.items:
        if (dest / i).exists() or (dest / i).is_symlink():
            pl.problems.append(f"{dest / i} already exists")
    moved = [repo / i for i in pl.items]
    for i in pl.items:
        for link in _links(repo / i):
            target = os.readlink(link)
            resolved = (link.parent / target) if not os.path.isabs(target) else Path(target)
            resolved = Path(os.path.normpath(resolved))
            into = next((m for m in moved if _inside(resolved, m)), None)
            new_link = dest / link.relative_to(repo)
            if os.path.isabs(target) and into is not None:
                pl.link_fixes.append(LinkFix(new_link, target, str(dest / resolved.relative_to(repo))))
            elif not os.path.isabs(target) and into is None:
                pl.link_fixes.append(LinkFix(new_link, target, str(resolved)))
    for f in YAML_FILES:
        if (repo / f).is_file():
            pl.yaml_paths += _repo_paths(repo, repo / f)
    if (repo / "config.yaml").is_file():
        try:
            raw = yaml.safe_load((repo / "config.yaml").read_text(encoding="utf-8")) or {}
        except yaml.YAMLError:
            raw = {}
        pl.port = int((raw.get("dashboard") or {}).get("port") or FIRST_PORT)
        fl = (raw.get("library") or {}).get("finder_link")
        if fl and "{instance}" not in str(fl):
            link = Path(str(fl)).expanduser()
            real = Path(os.path.realpath(link))
            if link.is_symlink() and _inside(real, repo / "data"):
                pl.finder_link, pl.finder_target = link, dest / real.relative_to(repo)
    other = find(name, root)
    if other is not None and other.port != pl.port:
        pl.problems.append(f"instances.yaml already has {name} on port {other.port}")
    return pl


def backup(pl: Plan) -> Path:
    out = pl.root / "backups" / f"{pl.name}-premigrate-{time.strftime('%Y%m%d-%H%M%S')}.tar.gz"
    out.parent.mkdir(parents=True, exist_ok=True)
    with tarfile.open(out, "w:gz") as tar:  # symlinks are stored as links (no dereference)
        for i in pl.items:
            tar.add(pl.repo / i, arcname=i)
    return out


def apply(pl: Plan) -> Path:
    """Backup, move, fix links, re-point the Finder link, register. Returns the backup path."""
    if pl.problems:
        raise RuntimeError("; ".join(pl.problems))
    archive = backup(pl)
    pl.dest.mkdir(parents=True, exist_ok=True)
    for i in pl.items:
        shutil.move(str(pl.repo / i), str(pl.dest / i))  # rename; across disks copytree(symlinks=True)
    for fix in pl.link_fixes:
        fix.link.unlink()
        fix.link.symlink_to(fix.new_target)
    if pl.finder_link is not None and pl.finder_target is not None:
        pl.finder_link.unlink()
        pl.finder_link.symlink_to(pl.finder_target, target_is_directory=True)
    rewrite_stored_paths(pl.repo, pl.dest)
    old = find(pl.name, pl.root)
    upsert(Instance(name=pl.name, port=pl.port, color=old.color if old else ""), pl.root)
    return archive


def rewrite_stored_paths(repo: Path, dest: Path) -> int:
    """Absolute paths into the moved data/ or workspace/ that Jarvis stored itself (on-demand agent folders,
    app file links) are rewritten to the new place. Returns the number of changed entries."""
    changed = 0
    pairs = [(f"{repo}/{d}/", f"{dest}/{d}/") for d in ("data", "workspace")]
    dyn = dest / "data" / "agents_dynamic.yaml"
    if dyn.is_file():
        text = dyn.read_text(encoding="utf-8")
        new = text
        for old, nw in pairs:
            new = new.replace(old, nw)
        if new != text:
            dyn.write_text(new, encoding="utf-8")
            changed += 1
    app_db = dest / "data" / "app.db"
    if app_db.is_file():
        con = sqlite3.connect(app_db)
        try:
            if con.execute("SELECT 1 FROM sqlite_master WHERE name='app_files'").fetchone():
                for old, nw in pairs:
                    cur = con.execute(
                        "UPDATE app_files SET path = ? || substr(path, ?) WHERE path LIKE ? || '%'",
                        (nw, len(old) + 1, old),
                    )
                    changed += cur.rowcount
                con.commit()
        finally:
            con.close()
    return changed
