"""Which extras the server has and needs, and what a ``uv sync`` would change in its environment.

``uv sync`` removes everything the command line does not name, without a warning. So the extras are worked
out from what is installed plus what the configs ask for, and uv's own dry run says what would go."""

from __future__ import annotations

import os
import re
import shutil
import tempfile
import tomllib
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from ...debugger import git as g
from ...update_canary.lockdiff import versions

Sh = Callable[[list[str], Path, float], g.Run]
SYNC_TIMEOUT = 1800.0
DEFAULT_EXTRAS = {"dev"}
"""Never passed: the same packages come with the default dependency group."""
_REQ_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
_DIFF = re.compile(r"^\s*([+\-~])\s+([A-Za-z0-9][A-Za-z0-9._-]*)(?:==(\S+))?")


def norm(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def extras_of(pyproject: str) -> dict[str, dict[str, bool]]:
    """extra -> {package: wanted on every platform (no marker)}."""
    raw = tomllib.loads(pyproject).get("project", {}).get("optional-dependencies", {})
    return {
        name: {norm(m.group(0)): ";" not in r for r in reqs if (m := _REQ_NAME.match(r))}
        for name, reqs in raw.items()
    }


def base_of(pyproject: str) -> set[str]:
    reqs = tomllib.loads(pyproject).get("project", {}).get("dependencies", [])
    return {norm(m.group(0)) for r in reqs if (m := _REQ_NAME.match(r))}


def installed(venv: Path) -> set[str]:
    """Names of the packages in a virtual environment (read from the folder, nothing is run)."""
    out = set()
    for pattern in ("lib/python*/site-packages/*.dist-info", "Lib/site-packages/*.dist-info"):
        for d in venv.glob(pattern):
            if (d / "METADATA").is_file():
                out.add(norm(d.name.removesuffix(".dist-info").rsplit("-", 1)[0]))
    return out


def installed_extras(pyproject: str, have: set[str]) -> list[str]:
    """Extras whose own packages (not default dependencies) are all there; packages for other platforms
    do not count against an extra."""
    base, out = base_of(pyproject), []
    for name, pkgs in extras_of(pyproject).items():
        own = {p: always for p, always in pkgs.items() if p not in base}
        if name in DEFAULT_EXTRAS or not own.keys() & have:
            continue
        if all(p in have for p, always in own.items() if always):
            out.append(name)
    return sorted(out)


def expected(pyproject: str, extras: list[str], have: set[str]) -> set[str]:
    """Packages that must be installed when these extras are on: those for every platform, plus the
    platform-specific ones this machine already had."""
    table = extras_of(pyproject)
    return {p for e in extras for p, always in table.get(e, {}).items() if always or p in have}


def find_uv() -> str:
    """uv on PATH, else where its installer puts it: a plain ssh command has a short PATH."""
    if found := shutil.which("uv"):
        return found
    home, brew = Path.home(), Path("/home", "linuxbrew", ".linuxbrew/bin/uv")
    for p in (home / ".local/bin/uv", home / ".cargo/bin/uv", home / "bin/uv", brew):
        if os.access(p, os.X_OK):
            return str(p)
    return ""


def sync_command(uv: str, extras: list[str]) -> list[str]:
    """``--frozen``: exactly the committed lock file, which also stays untouched (a clean tree)."""
    return [uv, "sync", "--frozen", *(a for e in extras for a in ("--extra", e))]


@dataclass
class Diff:
    changed: list[str] = field(default_factory=list)
    """"name old -> new"."""
    added: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)
    """Names that would be gone afterwards."""
    rebuild: bool = False
    """uv would throw the environment away and make a new one (other Python version)."""
    error: str = ""

    def summary(self) -> str:
        parts = [
            f"{len(items)} {word}"
            for items, word in (
                (self.changed, "changed"),
                (self.added, "added"),
                (self.removed, "removed"),
            )
            if items
        ]
        return "packages: " + (", ".join(parts) if parts else "no change")


def parse_diff(output: str, project: str = "personal-claude-assistant") -> Diff:
    """The ``+``/``-`` lines of ``uv sync --dry-run``."""
    old: dict[str, str] = {}
    new: dict[str, str] = {}
    for line in output.splitlines():
        if m := _DIFF.match(line):
            name = norm(m.group(2))
            if name != project and m.group(1) != "~":
                (old if m.group(1) == "-" else new)[name] = m.group(3) or ""
    return Diff(
        changed=[f"{n} {old[n]} -> {new[n]}" for n in sorted(old.keys() & new.keys())],
        added=sorted(new.keys() - old.keys()),
        removed=sorted(old.keys() - new.keys()),
    )


def dry_sync(
    sh: Sh, uv: str, venv: Path, pyproject: str, lock: str, extras: list[str], python: str = ""
) -> Diff:
    """What the sync to another version's lock file would do to the live environment; changes nothing."""
    with tempfile.TemporaryDirectory(prefix="jarvis-update-") as tmp:
        d = Path(tmp)
        (d / "pyproject.toml").write_text(pyproject, encoding="utf-8")
        (d / "uv.lock").write_text(lock, encoding="utf-8")
        if python:
            (d / ".python-version").write_text(python, encoding="utf-8")
        cmd = [*sync_command(uv, extras), "--dry-run", "--no-install-project", "--no-python-downloads"]
        r = sh(["env", f"UV_PROJECT_ENVIRONMENT={venv}", *cmd], d, 300)
    if not r.ok:
        return Diff(error=tail(r))
    diff = parse_diff(r.out + "\n" + r.err)
    diff.rebuild = bool(re.search(r"Would (replace|create)\b.*environment", r.out + r.err))
    return diff


def link_copy(src: Path, dst: Path) -> None:
    """A copy of an environment made of hard links: hardly any space, a few seconds. uv and Python replace
    files and never write into them, so the copy keeps the old packages. OSError on another disk."""
    shutil.copytree(src, dst, symlinks=True, copy_function=os.link)


def put_back(saved: Path, venv: Path) -> None:
    """The saved environment takes the place of the live one; `saved` stays for another try."""
    fresh, old = venv.with_name(".venv.back"), venv.with_name(".venv.old")
    for p in (fresh, old):
        shutil.rmtree(p, ignore_errors=True)
    link_copy(saved, fresh)
    if venv.exists():
        venv.rename(old)
    fresh.rename(venv)
    shutil.rmtree(old, ignore_errors=True)


def tail(r: g.Run, limit: int = 240) -> str:
    text = " ".join((r.err or r.out).split())
    return text[-limit:] or f"exit code {r.code}"


def by_hand(removed: list[str], old_lock: str) -> list[str]:
    """Removed packages the old lock file does not know: someone installed them by hand."""
    known = {norm(n) for n in versions(old_lock)}
    return [n for n in removed if n not in known]
