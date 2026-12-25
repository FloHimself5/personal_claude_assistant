"""What an update would do and whether it may run. Reads only, apart from ``git fetch``; a dry run fetches
into a throw-away repository instead."""

from __future__ import annotations

import json
import re
import shutil
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from ... import bootguard
from ...debugger import git as g
from ...debugger.git import GitError
from ..home import HOME_ENV, ROOT_ENV, instance_dir
from ..registry import Instance, load
from . import dbs, deps, logs
from .checkout import fetch_preview, preview
from .machine import MIN_BATTERY

RUNNING = ("active", "activating", "reloading", "running")
MIN_FREE_GB = 2.0
"""Room for the new packages; the databases (twice: before the update, at the stop) come on top."""
GB = 1024**3
SHOWN = 12
_TAG = re.compile(r"^v(\d+)\.(\d+)\.(\d+)$")


@dataclass
class Host:
    """The machine as the updater sees it; tests replace the parts."""

    root: Path
    repo: Path
    code: Path
    """Folder with the package the updater itself runs from (a copy, the checkout changes under it)."""
    service: Callable[[Instance], Any]
    jobs: Callable[[Path], int]
    healthy: Callable[[int], bool]
    sh: deps.Sh = g.run
    sleep: Callable[[float], None] = time.sleep
    clock: Callable[[], float] = time.monotonic
    free: Callable[[Path], int] = lambda p: shutil.disk_usage(p).free
    battery: Callable[[], int | None] = lambda: None
    """Charge in percent while running on battery, else None."""
    linger: Callable[[], bool | None] = lambda: None

    @property
    def venv(self) -> Path:
        return self.repo / ".venv"

    def probe(self, name: str, code: Path | None = None) -> tuple[dict[str, Any], str]:
        """The needs of an instance, read by the code in `code` (default: the own copy): (answer, error)."""
        env = [
            f"{HOME_ENV}={instance_dir(name, self.root)}",
            f"{ROOT_ENV}={self.root}",
            f"PYTHONPATH={code or self.code}",
            "PYTHONDONTWRITEBYTECODE=1",
        ]
        cmd = [str(self.venv / "bin/python"), "-m", "personal_claude_assistant.instances.update.probe"]
        r = self.sh(["env", *env, *cmd], instance_dir(name, self.root), 120)
        try:
            data = json.loads(r.out.strip().splitlines()[-1]) if r.ok else None
        except (ValueError, IndexError):
            data = None
        return (data, "") if isinstance(data, dict) else ({}, deps.tail(r))


@dataclass
class Plan:
    target: str = ""
    prev: str = ""
    new: str = ""
    prev_version: str = ""
    new_version: str = ""
    commits: list[str] = field(default_factory=list)
    extras: list[str] = field(default_factory=list)
    extras_prev: list[str] = field(default_factory=list)
    """For the way back: the same set, as far as the current version knows it."""
    extras_added: dict[str, str] = field(default_factory=dict)
    """Not (completely) installed today, but an enabled feature needs them: extra -> feature."""
    diff: deps.Diff = field(default_factory=deps.Diff)
    instances: list[dict[str, Any]] = field(default_factory=list)
    """The running ones, in restart order, with what `Host.probe` said and the features they run now."""
    notes: list[str] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    nothing: bool = False

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)

    def lines(self) -> list[str]:
        """The dry run's text."""
        out = [f"now   {self.prev_version} ({self.prev[:8]})"]
        if self.new:
            out.append(f"next  {self.new_version} ({self.new[:8]}, {self.target})")
        if self.nothing:
            out.append("Nothing to do: this version is already here.")
        elif self.new:
            out.append(f"commits: {len(self.commits)}")
            out += [f"  {c}" for c in self.commits[:SHOWN]]
            if len(self.commits) > SHOWN:
                out.append(f"  ... and {len(self.commits) - SHOWN} more")
            out.append(self.diff.summary())
            for sign, items in (("~", self.diff.changed), ("+", self.diff.added), ("-", self.diff.removed)):
                out += [f"  {sign} {i}" for i in items]
            out.append("extras kept: " + (", ".join(self.extras) or "none"))
            out += [f"extra added: {e}, needed for {why}" for e, why in self.extras_added.items()]
            names = ", ".join(i["name"] for i in self.instances)
            out.append(f"restart, one after the other: {names or 'none (no instance is running)'}")
        out += [f"note: {n}" for n in self.notes]
        out += [f"PROBLEM: {p}" for p in self.problems]
        return out


def newest_tag(repo: Path) -> str:
    tags = [t for t in g.git(repo, "tag", "--list", "v*").split() if _TAG.match(t)]
    return max(tags, key=lambda t: tuple(int(n) for n in _TAG.match(t).groups()), default="")  # type: ignore[union-attr]


def _show(repo: Path, ref: str, path: str) -> str:
    try:
        return g.git(repo, "show", f"{ref}:{path}")
    except GitError:
        return ""


def _git_part(p: Plan, repo: Path, to: str, view: Path) -> bool:
    """Target, commits and whether git allows it. False: no use in looking further. `view` is the
    checkout, or for a dry run the repository to fetch into."""
    try:
        p.prev = g.head(repo)
    except GitError as e:
        p.problems.append(f"{repo.name} is not a git checkout ({e})")
        return False
    p.prev_version = _show(repo, "HEAD", "VERSION").strip() or "?"
    if g.is_dirty(repo):
        files = [
            ln[3:] for ln in g.git(repo, "status", "--porcelain", "--untracked-files=no").splitlines() if ln
        ]
        p.problems.append(f"the checkout has uncommitted changes: {', '.join(files[:5])}")
    try:
        if view == repo:
            g.git(repo, "fetch", "--quiet", "--tags", "origin", timeout=300)
        else:
            fetch_preview(repo, view)
    except GitError as e:
        p.problems.append(f"git fetch failed: {e}")
        return False
    target = to or newest_tag(view)
    if not target:
        p.problems.append("no version tag found (choose one with --to, or --to main)")
        return False
    if target != "main" and not _TAG.match(target):
        p.problems.append(f"--to takes a version tag (v1.2.3) or main, not {target!r}")
        return False
    p.target, ref = target, "refs/remotes/origin/main" if target == "main" else f"refs/tags/{target}"
    try:
        p.new = g.git(view, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}").strip()
    except GitError:
        p.problems.append(f"{target} does not exist")
        return False

    def ancestor(a: str, b: str) -> bool:
        return g.run(["git", "-C", str(view), "merge-base", "--is-ancestor", a, b], view).ok

    if ancestor(p.new, p.prev):
        p.nothing, p.new = True, p.prev
    elif not ancestor(p.prev, p.new):
        p.problems.append(
            f"the checkout has commits that are not in {target}: a fast-forward is not possible"
        )
        return False
    p.new_version = _show(view, p.new, "VERSION").strip() or "?"
    p.commits = g.git(view, "log", "--format=%h %s", f"{p.prev}..{p.new}").splitlines()
    return True


def _instances_part(p: Plan, host: Host, force: bool) -> dict[str, str]:
    """Running instances, their jobs and features. Returns the extras the configs need."""
    needs: dict[str, str] = {}
    items = [i for i in load(host.root) if i.enabled]
    if not items:
        p.problems.append(f"no enabled instance in {host.root.name}/instances.yaml")
    for inst in items:
        home = instance_dir(inst.name, host.root)
        info, err = host.probe(inst.name)
        if err:
            p.problems.append(f"{inst.name}: its settings cannot be read: {err}")
            continue
        for extra, why in info["needs"].items():
            needs.setdefault(extra, why)
        if (bootguard.load(bootguard.flag_path(home)) or {}).get("state") == "pending":
            p.problems.append(f"{inst.name}: a fix from the debugger is still being checked; try again later")
        svc = host.service(inst)
        if svc.status().get("state") not in RUNNING:
            p.notes.append(f"{inst.name} is not running and stays stopped")
            continue
        if (n := host.jobs(home)) and not force:
            p.problems.append(f"{inst.name} has {n} running or waiting agent job(s): wait, or use --force")
        features, started = logs.last_start(Path(info["log_dir"]))
        if not features:
            p.notes.append(f"{inst.name}: no start found in its log, features cannot be compared")
        if info["start_check"] and not force and logs.last_check(Path(info["log_dir"])) is False:
            p.problems.append(
                f"{inst.name}: its last start has no 'start check ok' in the log, so nobody could tell if "
                "the update works: look at that first (or --force)"
            )
        p.instances.append({"name": inst.name, "features": sorted(features), "started": started, **info})
    return needs


def _deps_part(p: Plan, host: Host, needs: dict[str, str], allow_removals: bool, view: Path) -> None:
    uv = deps.find_uv()
    if not uv or not (host.venv / "bin/python").exists():
        p.problems.append(
            "uv not found (not on PATH, not in ~/.local/bin)"
            if not uv
            else "no .venv in the checkout: run uv sync once"
        )
        return
    now, then = _show(view, p.prev, "pyproject.toml"), _show(view, p.new, "pyproject.toml")
    old_lock, lock = _show(view, p.prev, "uv.lock"), _show(view, p.new, "uv.lock")
    have = deps.installed(host.venv)
    there = deps.installed_extras(now, have)
    wanted = sorted({*there, *needs})
    p.extras = [e for e in wanted if e in deps.extras_of(then)]
    p.extras_prev = [e for e in wanted if e in deps.extras_of(now)]
    missing = {e: why for e, why in needs.items() if e not in there}
    p.extras_added = {e: why for e, why in missing.items() if deps.expected(now, [e], have) - have}
    if p.nothing and p.extras_added:
        p.nothing = False  # same version, but a feature lost its package: repair that
        p.notes.append("same version, but the environment lacks a package an enabled feature needs")
    if p.nothing:
        return
    python = _show(view, p.new, ".python-version")
    p.diff = deps.dry_sync(host.sh, uv, host.venv, then, lock, p.extras, python)
    if p.diff.error:
        p.problems.append(f"uv cannot work out the packages: {p.diff.error}")
        return
    if p.diff.rebuild and not allow_removals:
        p.problems.append(
            "uv would replace the whole environment (another Python version); --allow-removals accepts that"
        )
    after = (have | set(p.diff.added)) - set(p.diff.removed)
    for extra in (e for e in wanted if e not in p.extras):  # the new version does not have it any more
        if gone := sorted(deps.expected(now, [extra], have) - after):
            why = needs.get(extra, "")
            if why or not allow_removals:
                hint = f"needed for {why}" if why else "--allow-removals accepts that"
                p.problems.append(
                    f"the update would leave out {', '.join(gone)} (extra {extra!r} is gone; {hint})"
                )
    if (hand := deps.by_hand(p.diff.removed, old_lock)) and not allow_removals:
        p.problems.append(
            f"the sync would remove packages installed by hand: {', '.join(hand)} "
            "(--allow-removals accepts that)"
        )


def _disk_part(p: Plan, host: Host) -> None:
    data = sum(dbs.size(Path(i["data_dir"])) for i in p.instances) + dbs.size(host.root / "shared")
    need = MIN_FREE_GB * GB + 2 * data
    for where in {host.root, host.repo}:
        if (free := host.free(where)) < need:
            p.problems.append(f"only {free / GB:.1f} GB free, the update wants {need / GB:.1f} GB")
            return


def _machine_part(p: Plan, host: Host) -> None:
    if (level := host.battery()) is not None:
        if level < MIN_BATTERY:
            p.problems.append(f"the server runs on battery with {level} % left: plug it in")
        else:
            p.notes.append(f"the server runs on battery ({level} %)")
    if host.linger() is False:
        p.notes.append(
            "linger is off: when nobody is logged in on the server, the update and the instances end with "
            'this session (once: loginctl enable-linger "$USER")'
        )


def build(
    host: Host, to: str = "", *, force: bool = False, allow_removals: bool = False, dry: bool = False
) -> Plan:
    """``dry``: leave even the refs of the checkout alone."""
    if not dry:
        return _build(host, to, force, allow_removals, host.repo)
    try:
        with preview(host.repo) as view:
            return _build(host, to, force, allow_removals, view)
    except GitError as e:
        return Plan(problems=[f"{host.repo.name} is not a usable git checkout ({e})"])


def _build(host: Host, to: str, force: bool, allow_removals: bool, view: Path) -> Plan:
    p = Plan()
    if not _git_part(p, host.repo, to, view):
        return p
    needs = _instances_part(p, host, force)
    _deps_part(p, host, needs, allow_removals, view)
    if p.nothing:
        p.notes, p.problems = p.notes + p.problems, []  # nothing will be touched
    else:
        _disk_part(p, host)
        _machine_part(p, host)
    return p
