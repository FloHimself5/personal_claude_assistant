"""Git side of the night shift (blocking: call via ``asyncio.to_thread``). Never pushes."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from ..debugger import git as g
from ..debugger.git import GitError

PREFIX = "night/"
REPORT_FILE = "NIGHT_REPORT.md"


def branch_for(day: str) -> str:
    return f"{PREFIX}{day}"


def prepare_worktree(repo: Path, wt: Path, branch: str, base: str) -> None:
    """Worktree at `wt` on `branch` (created from `base`; an existing branch/worktree is reused)."""
    exists = g.run(["git", "-C", str(repo), "rev-parse", "--verify", "-q", f"refs/heads/{branch}"], repo).ok
    if wt.exists() and exists:
        return
    wt.parent.mkdir(parents=True, exist_ok=True)
    if exists:
        g.git(repo, "worktree", "add", str(wt), branch)
    else:
        g.git(repo, "worktree", "add", "-b", branch, str(wt), base)
    exclude = Path(g.git(wt, "rev-parse", "--git-path", "info/exclude").strip())
    exclude = exclude if exclude.is_absolute() else wt / exclude
    exclude.parent.mkdir(parents=True, exist_ok=True)
    text = exclude.read_text(encoding="utf-8") if exclude.exists() else ""
    if REPORT_FILE not in text:  # the running report is never committed
        exclude.write_text(text + f"\n{REPORT_FILE}\n", encoding="utf-8")


def commits(repo: Path, base: str, branch: str) -> list[str]:
    """One line per commit on `branch` not in `base` (oldest first)."""
    out = g.git(repo, "log", "--reverse", "--format=%h %s", f"{base}..{branch}")
    return [ln for ln in out.splitlines() if ln.strip()]


def diffstat(repo: Path, base: str, branch: str) -> str:
    return g.git(repo, "diff", "--stat", f"{base}...{branch}").rstrip()


def shortstat(repo: Path, base: str, branch: str) -> str:
    return g.git(repo, "diff", "--shortstat", f"{base}...{branch}").strip()


def diff(repo: Path, base: str, branch: str, limit: int = 200_000) -> str:
    return g.git(repo, "diff", f"{base}...{branch}")[:limit]


def run_tests(wt: Path, cmd: list[str], timeout: float) -> tuple[bool, str]:
    r = g.run(cmd, wt, timeout)
    tail = "\n".join((r.out + r.err).strip().splitlines()[-3:])
    return r.ok, tail


def branches(repo: Path) -> list[str]:
    """Night branches, newest first (names sort by date)."""
    out = g.git(repo, "for-each-ref", "--format=%(refname:short)", f"refs/heads/{PREFIX}")
    return sorted((b for b in out.split() if b), reverse=True)


def is_merged(repo: Path, branch: str, base: str) -> bool:
    return g.run(["git", "-C", str(repo), "merge-base", "--is-ancestor", branch, base], repo).ok


def worktree_of(repo: Path, branch: str) -> Path | None:
    cur: Path | None = None
    for line in g.git(repo, "worktree", "list", "--porcelain").splitlines():
        if line.startswith("worktree "):
            cur = Path(line[9:])
        elif line == f"branch refs/heads/{branch}":
            return cur
    return None


def delete_branch(repo: Path, branch: str, wt: Path | None = None) -> None:
    g.remove_worktree(repo, wt or worktree_of(repo, branch) or Path("/nonexistent"), branch)


def merge_branch(repo: Path, branch: str, base: str) -> str:
    """Local merge into `base` (fast-forward when possible, else a merge commit). The repo must sit
    clean on `base`. Returns how it was merged."""
    if g.current_branch(repo) != base:
        raise GitError(f"the repo is on '{g.current_branch(repo)}', not '{base}'")
    if g.is_dirty(repo):
        raise GitError("the repo has uncommitted changes")
    if g.run(["git", "-C", str(repo), "merge", "--ff-only", branch], repo).ok:
        return "fast-forward"
    g.merge(repo, branch, f"Merge {branch} (night shift)")
    return "merge commit"


@dataclass
class Summary:
    branch: str
    commits: list[str] = field(default_factory=list)
    stat: str = ""
    short: str = ""
    questions: list[str] = field(default_factory=list)
    tests_ok: bool | None = None
    tests_tail: str = ""


def open_questions(report: str) -> list[str]:
    """Bullet lines under an 'Open questions' heading in NIGHT_REPORT.md."""
    out: list[str] = []
    on = False
    for line in report.splitlines():
        if line.lstrip().startswith("#"):
            on = "open question" in line.lower()
        elif on and line.strip().startswith(("-", "*")):
            out.append(line.strip().lstrip("-* ").strip())
    return out[:8]
