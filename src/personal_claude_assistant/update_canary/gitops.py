"""Git side of the update canary (blocking: call via ``asyncio.to_thread``). Never pushes."""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

from ..debugger import git as g
from ..debugger.git import GitError
from ..nightshift import gitops as ng

PREFIX = "deps/"
LOCK_FILE = "uv.lock"

prepare_worktree = ng.prepare_worktree  # same worktree machinery as the night shift
delete_branch = ng.delete_branch


def branch_for(day: str) -> str:
    return f"{PREFIX}{day}"


def show_base_lock(repo: Path, base: str) -> str:
    return g.git(repo, "show", f"{base}:{LOCK_FILE}")


def commit_lock(wt: Path, message: str) -> str:
    """Commit the lock file (and nothing else) on the worktree's branch."""
    g.git(wt, "add", LOCK_FILE)
    g.git(wt, "commit", "-q", "--no-verify", "-m", message)
    return g.head(wt)


def branches(repo: Path) -> list[str]:
    out = g.git(repo, "for-each-ref", "--format=%(refname:short)", f"refs/heads/{PREFIX}")
    return sorted((b for b in out.split() if b), reverse=True)


def stale_branches(repo: Path, today: date, keep_days: int) -> list[str]:
    out = []
    for b in branches(repo):
        try:
            d = date.fromisoformat(b.removeprefix(PREFIX))
        except ValueError:
            continue
        if today - d > timedelta(days=keep_days):
            out.append(b)
    return out


def merge_clean(repo: Path, branch: str, base: str) -> str:
    """Local merge into `base`: fast-forward, or a merge commit when `base` moved without a conflict.
    A conflict aborts the merge and raises GitError."""
    if g.current_branch(repo) != base:
        raise GitError(f"the repo is on '{g.current_branch(repo)}', not '{base}'")
    if g.is_dirty(repo):
        raise GitError("the repo has uncommitted changes")
    if g.run(["git", "-C", str(repo), "merge", "--ff-only", branch], repo).ok:
        return "fast-forward"
    try:
        g.merge(repo, branch, f"Merge {branch} (dependency update)")
    except GitError as e:
        raise GitError(f"{base} changed in a conflicting way; skip and check again next week ({e})") from e
    return "merge commit"
