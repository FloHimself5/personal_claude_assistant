"""``jarvis-instances share <feature> <name...>``: make instances share a feature's storage (share points).

Writes ``shared: {<feature>: [names]}`` to ``instances.yaml`` and moves the data once (tar.gz backup of
every touched file to ``<root>/backups/`` first):

- kitchen: the first listed instance's ``data/kitchen.db`` (+ ``-wal``/``-shm``, checkpointed first) moves
  to ``<root>/shared/kitchen/``; the other members' ``kitchen.db`` files are renamed ``*.pre-share``.
- home: the first member's ``data/hue/credentials.json`` is copied to ``<root>/shared/home/hue/``; the
  other members' copies are renamed ``*.pre-share``.
- messages: nothing to move; creates ``<root>/shared/messages/`` (``messages.db`` is made on first use).
  Members need not be stopped; they pick the share point up on their next start.

An existing shared file is kept (then every member's own copy is renamed). Members must be stopped, or
``--restart`` stops them, migrates and starts them again. Dry run unless ``apply``."""

from __future__ import annotations

import shutil
import sqlite3
import tarfile
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from .home import instance_dir
from .registry import find, load, load_shared, save
from .shared import FEATURES, feature_dir

PRE = ".pre-share"
KITCHEN_DB = "kitchen.db"
HUE_CREDS = Path("hue/credentials.json")
MESSAGES_DB = "messages.db"
NO_DATA = ("messages",)
"""Share points without per-instance data to bring along (registry entry + folder only)."""


@dataclass
class SharePlan:
    feature: str
    names: list[str]
    target: Path
    source: Path | None = None
    """File (kitchen: the db) that becomes the shared one; None: nothing to bring along."""
    move: bool = True
    """kitchen: move (+ -wal/-shm); home: copy."""
    retire: list[Path] = field(default_factory=list)
    """Members' own files renamed to ``*.pre-share``."""

    @property
    def touched(self) -> list[Path]:
        files = [self.source] if self.source else []
        files += self.retire
        if self.target.exists():
            files.append(self.target)
        out: list[Path] = []
        for f in files:
            out += [f, *_sidecars(f)] if self.feature == "kitchen" else [f]
        return [f for f in dict.fromkeys(out) if f.exists()]

    def describe(self) -> list[str]:
        lines = [f"shared: {self.feature}: [{', '.join(self.names)}] -> {self.target}"]
        if self.source:
            lines.append(f"  {'move' if self.move else 'copy'} {self.source} -> {self.target}")
        elif self.target.exists():
            lines.append(f"  keep existing {self.target}")
        else:
            lines.append("  nothing to bring along; created on first use")
        lines += [f"  rename {f} -> {f.name}{PRE}" for f in self.retire]
        return lines


def _sidecars(db: Path) -> list[Path]:
    return [db.with_name(db.name + s) for s in ("-wal", "-shm")]


def member_file(feature: str, name: str, root: Path) -> Path:
    data = instance_dir(name, root) / "data"
    return data / KITCHEN_DB if feature == "kitchen" else data / HUE_CREDS


def plan(feature: str, names: list[str], root: Path) -> SharePlan:
    if feature not in FEATURES:
        raise ValueError(f"unknown feature {feature!r} (one of: {', '.join(FEATURES)})")
    names = list(dict.fromkeys(names))
    if not names:
        raise ValueError("name at least one instance")
    for n in names:
        if find(n, root) is None or not instance_dir(n, root).is_dir():
            raise ValueError(f"unknown instance {n!r} (see: jarvis-instances list)")
    if feature in NO_DATA:
        return SharePlan(feature, names, feature_dir(feature, root) / MESSAGES_DB, move=False)
    rel = KITCHEN_DB if feature == "kitchen" else HUE_CREDS
    target = feature_dir(feature, root) / rel
    p = SharePlan(feature, names, target, move=feature == "kitchen")
    own = [(n, member_file(feature, n, root)) for n in names]
    first = own[0][1]
    if not target.exists() and first.exists():
        p.source = first
    for _n, f in own:
        if f.exists() and f != p.source:
            p.retire.append(f)
    return p


def backup(p: SharePlan, root: Path) -> Path | None:
    files = p.touched
    if not files:
        return None
    out = root / "backups" / f"share-{p.feature}-{time.strftime('%Y%m%d-%H%M%S')}.tar.gz"
    out.parent.mkdir(parents=True, exist_ok=True)
    with tarfile.open(out, "w:gz") as tar:
        for f in files:
            tar.add(f, arcname=str(f.relative_to(root)) if f.is_relative_to(root) else f.name)
    return out


def checkpoint(db: Path) -> None:
    """Fold the WAL into the db file so the move carries everything."""
    con = sqlite3.connect(db, timeout=10)
    try:
        con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    finally:
        con.close()


def apply(p: SharePlan, root: Path) -> Path | None:
    """Backup, move/copy, rename, then write the registry; returns the backup path."""
    bak = backup(p, root)
    p.target.parent.mkdir(parents=True, exist_ok=True)
    if p.source is not None:
        if p.move:
            checkpoint(p.source)
            shutil.move(str(p.source), str(p.target))
            for side in _sidecars(p.source):
                if side.exists():
                    shutil.move(str(side), str(p.target.with_name(side.name)))
        else:
            shutil.copy2(p.source, p.target)
    for f in p.retire:
        if p.feature == "kitchen":
            checkpoint(f)
            for side in _sidecars(f):
                if side.exists():
                    side.rename(side.with_name(side.name + PRE))
        f.rename(f.with_name(f.name + PRE))
    shared = load_shared(root)
    shared[p.feature] = p.names
    save(load(root), root, shared=shared)
    return bak


def run(
    feature: str,
    names: list[str],
    root: Path,
    *,
    do_apply: bool,
    restart: bool,
    service: Callable[[str], object],
    echo: Callable[[str], None] = print,
) -> int:
    """CLI body; ``service(name)`` returns a launchd ``Service`` (loaded/stop/start)."""
    try:
        p = plan(feature, names, root)
    except ValueError as e:
        echo(f"error: {e}")
        return 2
    running = [n for n in p.names if service(n).loaded()]  # type: ignore[attr-defined]
    for line in p.describe():
        echo(line)
    if feature in NO_DATA and not restart:
        if running:
            echo(f"running: {', '.join(running)}; restart them to enable (or pass --restart)")
        running = []
    if running and not restart:
        echo(
            f"error: running: {', '.join(running)}. Stop them first "
            f"(jarvis-instances stop <name>) or pass --restart."
        )
        return 1
    if not do_apply:
        if running:
            echo(f"would stop and restart: {', '.join(running)}")
        echo("dry run; add --apply to do it")
        return 0
    for n in running:
        service(n).stop()  # type: ignore[attr-defined]
        echo(f"{n}: stopped")
    bak = apply(p, root)
    if bak:
        echo(f"backup: {bak}")
    echo(f"{feature} shared by {', '.join(p.names)}")
    rc = 0
    for n in running:
        err = service(n).start()  # type: ignore[attr-defined]
        echo(f"{n}: {err or 'started'}")
        rc = rc or (1 if err else 0)
    return rc
