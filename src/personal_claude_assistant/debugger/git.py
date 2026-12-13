"""Small git helpers for the debugger (blocking; call them via ``asyncio.to_thread``). Never pushes."""

from __future__ import annotations

import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from ..diagnostics.redact import hide_home

GIT_TIMEOUT = 60


class GitError(Exception):
    """A git command failed (message: the command's stderr, shortened)."""


@dataclass
class Run:
    code: int
    out: str
    err: str

    @property
    def ok(self) -> bool:
        return self.code == 0


def run(args: list[str], cwd: Path, timeout: float = GIT_TIMEOUT) -> Run:
    """Run a command (no shell); a timeout counts as failure (code 124)."""
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}
    env.pop("VIRTUAL_ENV", None)  # `uv run` in a worktree must use the worktree's own venv
    try:
        # UTF-8 with replacement, not the locale's code page: git and test output is UTF-8 on every OS,
        # and a stray byte must not turn into a UnicodeDecodeError.
        r = subprocess.run(
            args, cwd=cwd, capture_output=True, encoding="utf-8", errors="replace", timeout=timeout, env=env
        )
    except subprocess.TimeoutExpired as e:
        out = e.stdout.decode(errors="replace") if isinstance(e.stdout, bytes) else (e.stdout or "")
        return Run(124, out, f"timed out after {timeout:.0f}s")
    except OSError as e:
        return Run(127, "", str(e))
    return Run(r.returncode, r.stdout, r.stderr)


def git(repo: Path, *args: str, timeout: float = GIT_TIMEOUT) -> str:
    r = run(["git", "-C", str(repo), *args], repo if repo.is_dir() else Path.cwd(), timeout)
    if not r.ok:
        # the message is quoted in chat ("Not merged: …"): git names absolute paths, so hide the home folder
        raise GitError(hide_home(" ".join((r.err or r.out).split()))[:300] or f"git {args[0]} failed")
    return r.out


def head(repo: Path) -> str:
    return git(repo, "rev-parse", "HEAD").strip()


def current_branch(repo: Path) -> str:
    return git(repo, "rev-parse", "--abbrev-ref", "HEAD").strip()


def is_dirty(repo: Path) -> bool:
    """Uncommitted changes to tracked files (untracked files don't count)."""
    return bool(git(repo, "status", "--porcelain", "--untracked-files=no").strip())


def has_changes(worktree: Path) -> bool:
    """Any change in a worktree, untracked (not ignored) files included."""
    return bool(git(worktree, "status", "--porcelain").strip())


def add_worktree(repo: Path, worktree: Path, branch: str) -> None:
    """New branch `branch` from HEAD checked out at `worktree` (outside the repo)."""
    worktree.parent.mkdir(parents=True, exist_ok=True)
    git(repo, "worktree", "add", "-b", branch, str(worktree), "HEAD")


def add_detached_worktree(repo: Path, worktree: Path) -> None:
    """Detached checkout of HEAD at `worktree` (tracked files only: no private config or data)."""
    worktree.parent.mkdir(parents=True, exist_ok=True)
    git(repo, "worktree", "add", "--detach", str(worktree), "HEAD")


def remove_worktree(repo: Path, worktree: Path, branch: str | None) -> None:
    """Remove the worktree and delete its branch (if any); missing parts are fine."""
    if worktree.exists():
        try:
            git(repo, "worktree", "remove", "--force", str(worktree))
        except GitError:
            shutil.rmtree(worktree, ignore_errors=True)
    run(["git", "-C", str(repo), "worktree", "prune"], repo)
    if branch:
        run(["git", "-C", str(repo), "branch", "-D", branch], repo)


def commit_all(worktree: Path, message: str) -> str:
    git(worktree, "add", "-A")
    git(worktree, "commit", "-q", "--no-verify", "-m", message)
    return head(worktree)


def diff_stat(worktree: Path) -> str:
    return git(worktree, "diff", "--stat", "HEAD~1", "HEAD").rstrip()


def patch(worktree: Path) -> str:
    return git(worktree, "format-patch", "-1", "--stdout", "HEAD")


def merge(repo: Path, branch: str, message: str) -> str:
    """Merge `branch` into the current branch with a merge commit; aborts and raises on conflict."""
    try:
        git(repo, "merge", "--no-ff", "--no-edit", "-m", message, branch)
    except GitError:
        run(["git", "-C", str(repo), "merge", "--abort"], repo)
        raise
    return head(repo)


def revert_merge(repo: Path, merge_commit: str) -> str:
    """Revert a merge commit (keeps history); aborts and raises on conflict."""
    try:
        git(repo, "revert", "--no-edit", "-m", "1", merge_commit)
    except GitError:
        run(["git", "-C", str(repo), "revert", "--abort"], repo)
        raise
    return head(repo)
