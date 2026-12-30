"""``jarvis-instances share <feature> <name...>``: make instances share a feature's storage (share points).

Writes ``shared: {<feature>: [names]}`` to ``instances.yaml`` and moves the data once (tar.gz backup of
every touched file to ``<root>/backups/`` first):

- kitchen: the first listed instance's ``data/kitchen.db`` (+ ``-wal``/``-shm``, checkpointed first) moves
  to ``<root>/shared/kitchen/``; the other members' ``kitchen.db`` files are renamed ``*.pre-share``.
- home: the first member's ``data/hue/credentials.json`` is copied to ``<root>/shared/home/hue/``; the
  other members' copies are renamed ``*.pre-share``.
- messages: nothing to move; creates ``<root>/shared/messages/`` (``messages.db`` is made on first use).
  Members need not be stopped; they pick the share point up on their next start.
- ideas: the first member's real ``workspace/plans/ideas.md`` moves to ``<root>/shared/ideas/ideas.md``;
  the other members' files are appended (lines already there skipped) and renamed ``*.pre-share``; then
  every member's ``workspace/plans/ideas.md`` becomes a relative symlink to the shared file. The members'
  own inbox files (``workspace/ideas.md``, where chat/voice/app notes were written before sharing) are
  folded in as well (by timestamp, lines already there skipped) and renamed ``ideas.md.pre-share-<date>``,
  so the shared file works from the first message. Members need not be stopped; a restart lets their
  workspace guard allow the shared file (the store also merges a leftover own file on its first start).

- wall: nothing to move; needs a household instance (instances/household.py) among the members. Each person's
  Jarvis starts to publish its due to-dos there while it runs (todos/wall.py), no restart needed.
- ring: nothing to move, also needs the household instance: "find a phone" at its display
  (findphone/kiosk_ring.py), no restart needed.

- mealplan: the members' own ``data/mealplan.db`` are merged into ``<root>/shared/mealplan/mealplan.db``
  (``mealplan/merge.py``: an evening both planned keeps both dinners until one is chosen), then renamed
  ``*.pre-share``. Needs the kitchen shared by the same members (the plan names its recipes).

An existing shared file is kept (then every member's own copy is renamed). Members must be stopped, or
``--restart`` stops them, migrates and starts them again. Dry run unless ``apply``."""

from __future__ import annotations

import os
import shutil
import sqlite3
import tarfile
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from ..findphone.kiosk_ring import FOLDER as RING_FOLDER
from ..ideas.store import merge_legacy
from ..todos.wall import FOLDER as WALL_FOLDER
from ..util import atomic
from ..util.db import read_only_uri
from .home import instance_dir
from .household import SHARES
from .registry import find, load, load_shared, save
from .shared import FEATURES, feature_dir

PRE = ".pre-share"
KITCHEN_DB = "kitchen.db"
HUE_CREDS = Path("hue/credentials.json")
MESSAGES_DB = "messages.db"
JOKES_DB = "jokes.db"
EXPENSES_DB = "expenses.db"
US_DB = "us.db"
CONTRACTS_DB = "contracts.db"
MEALPLAN_DB = "mealplan.db"
IDEAS = "ideas.md"
IDEAS_HEADER = "# Ideas\n\n"
NO_DATA = ("messages", "jokes", "expenses", "us", "contracts", "wall", "ring")
"""Share points without per-instance data to bring along (registry entry + folder only)."""
NO_STOP = ("messages", "ideas", "jokes", "expenses", "us", "contracts", "wall", "ring")
"""Share points whose members may keep running during the migration (restart to turn them on)."""
WITH_WAL = ("kitchen", "mealplan")
"""SQLite share points whose files are moved or renamed: their ``-wal``/``-shm`` go along."""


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
    """Members' own files renamed to ``*.pre-share`` (ideas: after appending their lines)."""
    links: list[Path] = field(default_factory=list)
    """ideas: members' ``plans/ideas.md`` paths that become symlinks to the shared file."""
    legacy: list[Path] = field(default_factory=list)
    """ideas: members' own inbox files (``workspace/ideas.md``) folded into the shared file."""
    root: Path | None = None
    """contracts, mealplan: the instances root (to find every member's own db)."""
    notes: list[str] = field(default_factory=list)

    @property
    def touched(self) -> list[Path]:
        files = [self.source] if self.source else []
        files += self.retire + self.legacy
        if self.target.exists():
            files.append(self.target)
        out: list[Path] = []
        for f in files:
            out += [f, *_sidecars(f)] if self.feature in WITH_WAL else [f]
        return [f for f in dict.fromkeys(out) if f.exists()]

    def describe(self) -> list[str]:
        lines = [f"shared: {self.feature}: [{', '.join(self.names)}] -> {self.target}"]
        if self.source:
            lines.append(f"  {'move' if self.move else 'copy'} {self.source} -> {self.target}")
        elif self.target.exists():
            lines.append(f"  keep existing {self.target}")
        else:
            lines.append("  nothing to bring along; created on first use")
        merge = "append new lines to the shared file, then " if self.feature == "ideas" else ""
        lines += [f"  {merge}rename {f} -> {f.name}{PRE}" for f in self.retire]
        lines += [
            f"  merge {f} into the shared file, then rename it -> {f.name}.pre-share-<date>"
            for f in self.legacy
        ]
        lines += [f"  link {f} -> {self.target}" for f in self.links]
        if self.feature == "contracts" and self.root is not None:
            lines.append(
                "  merge the members' contracts.db into the shared one (backups first, originals kept):"
            )
            lines += [f"  {x}" for x in run_contracts_merge(self, dry_run=True).lines()]
        if self.feature == "mealplan":
            lines += [f"  {x}" for x in run_mealplan_merge(self, dry_run=True).lines()]
        lines += [f"  note: {x}" for x in self.notes]
        return lines


def _sidecars(db: Path) -> list[Path]:
    return [db.with_name(db.name + s) for s in ("-wal", "-shm")]


def member_file(feature: str, name: str, root: Path) -> Path:
    if feature == "ideas":
        return instance_dir(name, root) / "workspace" / "plans" / IDEAS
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
    nobody = [i.name for i in load(root) if i.household]
    if feature not in SHARES and (wrong := [n for n in names if n in nobody]):
        raise ValueError(
            f"{', '.join(wrong)} belongs to nobody: only {', '.join(SHARES)} can be shared with it"
        )
    if feature in ("wall", "ring") and not set(names) & set(nobody):
        raise ValueError(
            f"the share point {feature} needs the household's instance among its members; "
            "first: jarvis-instances new home --household"
        )
    if feature in NO_DATA:
        db = {
            "jokes": JOKES_DB,
            "expenses": EXPENSES_DB,
            "us": US_DB,
            "contracts": CONTRACTS_DB,
            "wall": f"{WALL_FOLDER}/todos-*.json",
            "ring": f"{RING_FOLDER}/*.json",
        }.get(feature, MESSAGES_DB)
        return SharePlan(feature, names, feature_dir(feature, root) / db, move=False, root=root)
    if feature == "mealplan":
        return _mealplan_plan(names, root)
    rel = {"kitchen": KITCHEN_DB, "ideas": IDEAS}.get(feature, HUE_CREDS)
    target = feature_dir(feature, root) / rel
    p = SharePlan(feature, names, target, move=feature in ("kitchen", "ideas"))
    own = [(n, member_file(feature, n, root)) for n in names]
    if feature == "ideas":
        own = [(n, f) for n, f in own if not _links_to(f, target)]
        p.links = [f for _n, f in own]
        p.legacy = [
            f
            for n in names
            if (f := instance_dir(n, root) / "workspace" / IDEAS).is_file() and not f.is_symlink()
        ]
        own = [(n, f) for n, f in own if not f.is_symlink()]  # a link elsewhere is just replaced
    first = own[0][1] if own else None
    if first is not None and not target.exists() and first.exists():
        p.source = first
    for _n, f in own:
        if f.exists() and f != p.source:
            p.retire.append(f)
    return p


def _own_mealplan(name: str, root: Path) -> Path:
    return instance_dir(name, root) / "data" / MEALPLAN_DB


def _mealplan_plan(names: list[str], root: Path) -> SharePlan:
    if not set(names) <= set(load_shared(root).get("kitchen") or []):
        raise ValueError(
            "a shared meal plan needs a shared kitchen (it names the kitchen's recipes); first: "
            f"jarvis-instances share kitchen {' '.join(names)}"
        )
    p = SharePlan("mealplan", names, feature_dir("mealplan", root) / MEALPLAN_DB, move=False, root=root)
    p.retire = [f for n in names if (f := _own_mealplan(n, root)).is_file()]
    for n in names:
        if not _mealplan_on(instance_dir(n, root)):
            p.notes.append(
                f"{n}: mealplan.enabled is not on in config.yaml, so {n} will not see the plan yet"
            )
    return p


def _mealplan_on(base: Path) -> bool:
    import yaml

    from .overrides import load as load_overrides
    from .overrides import merge as merge_overrides

    try:
        cfg = yaml.safe_load((base / "config.yaml").read_text(encoding="utf-8")) or {}
        cfg = merge_overrides(cfg, load_overrides(base))
        return bool((cfg.get("mealplan") or {}).get("enabled"))
    except Exception:  # noqa: BLE001 - only a hint
        return False


def _kitchen_shared_at(root: Path) -> datetime | None:
    """When the kitchen was shared last (from its backup's name)."""
    stamps = sorted(f.name[14:29] for f in (root / "backups").glob("share-kitchen-*.tar.gz"))
    try:
        return datetime.strptime(stamps[-1], "%Y%m%d-%H%M%S").astimezone() if stamps else None
    except ValueError:
        return None


def mealplan_sources(names: list[str], root: Path) -> list:
    from ..mealplan.merge import Source, recipe_map

    kitchen, at = feature_dir("kitchen", root) / KITCHEN_DB, _kitchen_shared_at(root)
    out = []
    for n in names:
        others = [x for x in names if x != n]
        src = Source(n, _own_mealplan(n, root), others[0] if len(others) == 1 else "")
        old = member_file("kitchen", n, root)
        old = old.with_name(old.name + PRE)
        if old.is_file() and kitchen.is_file():
            when = at or datetime.fromtimestamp(old.stat().st_mtime).astimezone()
            src.recipe = recipe_map(old, kitchen, when)
        out.append(src)
    return out


def run_mealplan_merge(p: SharePlan, *, dry_run: bool):  # noqa: ANN201
    from ..mealplan.merge import merge

    assert p.root is not None
    return merge(mealplan_sources(p.names, p.root), p.target, dry_run=dry_run)


def _free_name(f: Path) -> Path:
    """``<f>.pre-share``, or ``.pre-share-2`` ... when an earlier one is there (it is never overwritten)."""
    out, n = f.with_name(f.name + PRE), 2
    while out.exists():
        out, n = f.with_name(f"{f.name}{PRE}-{n}"), n + 1
    return out


def _library_dir(name: str, root: Path) -> Path:
    base = instance_dir(name, root)
    try:
        import yaml

        cfg = yaml.safe_load((base / "config.yaml").read_text(encoding="utf-8")) or {}
        d = (cfg.get("library") or {}).get("dir") or ""
    except Exception:  # noqa: BLE001 - no/odd config: the default library
        d = ""
    p = Path(str(d)).expanduser() if d else Path("data") / "library"
    return p if p.is_absolute() else base / p


def contract_sources(names: list[str], root: Path) -> list:
    """Each member's ``contracts.db`` with a resolver for its ``doc`` (paperwork id or library path)."""
    from ..contracts.merge import Source

    out = []
    for n in names:
        base, lib = instance_dir(n, root), _library_dir(n, root)

        def resolve(doc: str, base: Path = base, lib: Path = lib) -> Path | None:
            rel = doc
            if doc.startswith("paperwork:"):
                try:
                    con = sqlite3.connect(read_only_uri(base / "data" / "paperwork.db"), uri=True)
                    try:
                        r = con.execute("SELECT path FROM letters WHERE id=?", (int(doc[10:]),)).fetchone()
                    finally:
                        con.close()
                except (sqlite3.Error, ValueError):
                    return None
                if not r:
                    return None
                rel = r[0]
            p = Path(rel).expanduser()
            p = p if p.is_absolute() else lib / p
            return p if p.is_file() else None

        out.append(Source(base / "data" / CONTRACTS_DB, resolve))
    return out


def run_contracts_merge(p: SharePlan, *, dry_run: bool):  # noqa: ANN201
    from ..contracts.merge import merge

    assert p.root is not None
    return merge(contract_sources(p.names, p.root), p.target, dry_run=dry_run)


def _links_to(link: Path, target: Path) -> bool:
    return link.is_symlink() and link.resolve() == target.resolve()


def merge_lines(target: Path, extra: Path) -> int:
    """Append ``extra``'s non-empty lines that ``target`` doesn't have yet; returns how many."""
    have = target.read_text(encoding="utf-8") if target.exists() else IDEAS_HEADER
    seen = {line.strip() for line in have.splitlines()}
    new: list[str] = []
    for line in extra.read_text(encoding="utf-8").splitlines():
        if line.strip() and line.strip() not in seen:
            seen.add(line.strip())
            new.append(line.rstrip())
    if new or not target.exists():
        sep = "" if not have or have.endswith("\n") else "\n"
        atomic.write_text(target, have + sep + "".join(f"{line}\n" for line in new))
    return len(new)


def can_symlink(folder: Path) -> bool:
    """Whether this user may create symlinks under ``folder`` (Windows: only with Developer Mode or as
    administrator; some network and FAT volumes: never)."""
    try:
        with tempfile.TemporaryDirectory(dir=folder, prefix=".linkcheck-") as tmp:
            (Path(tmp) / "link").symlink_to("target")
    except (OSError, NotImplementedError):
        return False
    return True


def _link(link: Path, target: Path) -> None:
    link.parent.mkdir(parents=True, exist_ok=True)
    if link.is_symlink():
        link.unlink()
    link.symlink_to(os.path.relpath(target, link.parent.resolve()))


def backup(p: SharePlan, root: Path) -> Path | None:
    files = p.touched
    if not files:
        return None
    out = root / "backups" / f"share-{p.feature}-{time.strftime('%Y%m%d-%H%M%S')}.tar.gz"
    out.parent.mkdir(parents=True, exist_ok=True)
    with tarfile.open(out, "w:gz") as tar:
        for f in files:
            tar.add(f, arcname=str(f.relative_to(root)) if f.is_relative_to(root) else f.name)
    out.chmod(0o600)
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
    p.target.parent.chmod(0o700)  # like an instance's own folder: the files in it have the default mode
    if p.feature == "contracts":
        run_contracts_merge(p, dry_run=False)  # timestamped *.bak-<time> copies next to each db
    if p.feature == "mealplan":
        for f in p.retire:
            checkpoint(f)
        run_mealplan_merge(p, dry_run=False)  # all or nothing: raises before anything is renamed
        # The entry comes before the renames: stopped in between, everybody already uses the merged plan
        # (never an empty own one), and running it again only finishes the renames.
        _register(p, root)
        for f in p.retire:
            f.replace(_free_name(f))
    if p.source is not None:
        if p.move:
            if p.feature == "kitchen":
                checkpoint(p.source)
            shutil.move(str(p.source), str(p.target))
            for side in _sidecars(p.source) if p.feature == "kitchen" else []:
                if side.exists():
                    shutil.move(str(side), str(p.target.with_name(side.name)))
        else:
            shutil.copy2(p.source, p.target)
    for f in p.retire if p.feature != "mealplan" else []:
        if p.feature == "ideas":
            merge_lines(p.target, f)
        if p.feature == "kitchen":
            checkpoint(f)
            for side in _sidecars(f):
                if side.exists():
                    side.replace(side.with_name(side.name + PRE))
        f.replace(f.with_name(f.name + PRE))  # replace: Windows' rename refuses an existing target
    if p.feature == "ideas":
        for f in p.legacy:
            merge_legacy(p.target, f, time.strftime("%Y%m%d"))
        if not p.target.exists() or p.target.stat().st_size == 0:
            p.target.write_text(IDEAS_HEADER, encoding="utf-8")
        for link in p.links:
            _link(link, p.target)
    _register(p, root)
    return bak


def _register(p: SharePlan, root: Path) -> None:
    shared = load_shared(root)
    shared[p.feature] = p.names
    save(load(root), root, shared=shared)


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
    try:
        lines = p.describe()
    except (
        sqlite3.Error,
        ValueError,
        RuntimeError,
    ) as e:  # a damaged file, or a merge that would lose something
        echo(f"error: {e}; nothing was changed")
        return 1
    for line in lines:
        echo(line)
    if feature in NO_STOP and not restart:
        if running and feature not in ("wall", "ring"):  # these are picked up while they run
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
    if p.links and not can_symlink(root):
        # Checked before anything is stopped or moved: the links are the last step of the migration.
        echo(
            f"error: cannot create symbolic links under {root}; nothing was changed. "
            "On Windows turn on Developer Mode (or run as administrator) and try again."
        )
        return 1
    for n in running:
        service(n).stop()  # type: ignore[attr-defined]
        echo(f"{n}: stopped")
    try:
        bak = apply(p, root)
    except Exception as e:  # noqa: BLE001 - the members must come back up whatever happened
        echo(f"error: {e}. The backup is in {root / 'backups'}")
        for n in running:
            err = service(n).start()  # type: ignore[attr-defined]
            echo(f"{n}: {err or 'started again'}")
        return 1
    if bak:
        echo(f"backup: {bak}")
    echo(f"{feature} shared by {', '.join(p.names)}")
    rc = 0
    for n in running:
        err = service(n).start()  # type: ignore[attr-defined]
        echo(f"{n}: {err or 'started'}")
        rc = rc or (1 if err else 0)
    return rc
