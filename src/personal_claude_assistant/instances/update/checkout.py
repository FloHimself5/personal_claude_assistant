"""Git around an update: look at a newer version without touching the checkout, and put a half-changed
checkout back."""

from __future__ import annotations

import shutil
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from ...debugger import git as g


def git_path(repo: Path, name: str) -> Path:
    return repo / g.git(repo, "rev-parse", "--git-path", name).strip()


@contextmanager
def preview(repo: Path) -> Iterator[Path]:
    """A throw-away repository that borrows the checkout's objects: a dry run fetches into it, so not even
    the refs of the checkout change."""
    with tempfile.TemporaryDirectory(prefix="jarvis-update-") as tmp:
        bare = Path(tmp) / "preview.git"
        objects = git_path(repo, "objects").resolve()
        g.git(Path(tmp), "init", "--quiet", "--bare", str(bare))
        (bare / "objects/info").mkdir(parents=True, exist_ok=True)
        (bare / "objects/info/alternates").write_text(f"{objects}\n", encoding="utf-8")
        if (shallow := git_path(repo, "shallow")).is_file():
            shutil.copyfile(shallow, bare / "shallow")
        yield bare


def fetch_preview(repo: Path, bare: Path) -> None:
    url = g.git(repo, "remote", "get-url", "origin").strip()
    refs = ("+refs/heads/main:refs/remotes/origin/main", "+refs/tags/*:refs/tags/*")
    g.git(repo, f"--git-dir={bare}", "fetch", "--quiet", "--no-tags", url, *refs, timeout=300)


def _locks(repo: Path) -> list[Path]:
    names = ["index.lock", "HEAD.lock"]
    if (branch := g.current_branch(repo)) != "HEAD":
        names.append(f"refs/heads/{branch}.lock")
    return [p for n in names if (p := git_path(repo, n)).exists()]


def untouched(repo: Path, commit: str) -> bool:
    return g.head(repo) == commit and not g.is_dirty(repo) and not _locks(repo)


def repair(repo: Path, prev: str, new: str, aside: Path) -> None:
    """Back to `prev` after git was cut off while switching between `prev` and `new`. The checkout was clean
    when that began. Whatever differs is still kept in `aside`: it may have been edited since."""
    aside.mkdir(parents=True, exist_ok=True)
    for lock in _locks(repo):  # of the git process that died
        lock.unlink(missing_ok=True)
    (aside / "changes.patch").write_text(g.git(repo, "diff", "--binary", "HEAD"), encoding="utf-8")
    # files the new version adds may be unknown to git: they would stay behind and block the next update
    added = g.git(repo, "diff", "--name-only", "--no-renames", "--diff-filter=A", "-z", prev, new)
    for name in filter(None, added.split("\0")):
        if (f := repo / name).is_file() or f.is_symlink():
            (aside / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(f), str(aside / name))
    g.git(repo, "reset", "--hard", "--quiet", prev, timeout=300)
