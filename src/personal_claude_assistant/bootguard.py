"""Pre-start guard for a debugger fix that was just applied. Stdlib only; import it before the app.

The launchd entry runs ``bootguard.run()`` first. While a fix is pending (flag file
``<instance dir>/data/debugger-applied.json``, written by Apply; it names the git repo to revert), every
start counts; the app removes the
flag once it is healthy (chat connected). After ``max_boots`` starts without that, the merge is
reverted (``git revert -m 1``) and the process exits non-zero so launchd restarts on the old code —
even when the new code crashes on import, before the app could do anything."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

FLAG_NAME = "debugger-applied.json"
GIT_TIMEOUT = 60
_checked = False


def flag_path(home: Path) -> Path:
    """The flag in ``<home>/data`` (home: the instance folder / working directory)."""
    return Path(home) / "data" / FLAG_NAME


def load(path: Path) -> dict[str, Any] | None:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def save(path: Path, data: dict[str, Any]) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data), encoding="utf-8")
    os.replace(tmp, path)


def clear(path: Path) -> None:
    try:
        Path(path).unlink()
    except FileNotFoundError:
        pass


def revert(repo: Path, merge_commit: str) -> tuple[bool, str]:
    """``git revert -m 1 <merge>`` (aborted on conflict). Returns (ok, error text)."""

    def git(*args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["git", "-C", str(repo), *args],
            capture_output=True,
            encoding="utf-8",  # not the locale's code page (Windows), and never fail on odd bytes:
            errors="replace",  # a decode error here would keep the service from starting
            timeout=GIT_TIMEOUT,
        )

    try:
        r = git("revert", "--no-edit", "-m", "1", merge_commit)
        if r.returncode == 0:
            return True, ""
        git("revert", "--abort")
        return False, " ".join((r.stderr or r.stdout).split())[:300]
    except (OSError, subprocess.TimeoutExpired) as e:
        return False, str(e)


def check(home: Path) -> str | None:
    """Count this start of a pending fix; roll it back when it reached max_boots.
    Returns None (nothing pending), "pending" or the rollback outcome."""
    path = flag_path(home)
    data = load(path)
    if data is None or data.get("state") != "pending":
        return None
    data["boots"] = int(data.get("boots", 0)) + 1
    if data["boots"] < int(data.get("max_boots", 3)):
        save(path, data)
        return "pending"
    repo = Path(data.get("repo") or home)
    ok, err = revert(repo, str(data.get("merge_head", "")))
    reason = f"did not become healthy in {data['boots']} starts"
    data["state"], data["reason"] = ("rolled_back", reason) if ok else ("rollback_failed", f"{reason}; {err}")
    save(path, data)
    return data["state"]


def run(repo: Path | None = None) -> None:
    """Entry hook (once per process): exits with 1 after a rollback so launchd restarts the old code."""
    global _checked
    if _checked:
        return
    _checked = True
    try:
        outcome = check(Path(repo) if repo is not None else Path.cwd())
    except Exception as e:  # never block the start because of the guard itself
        print(f"bootguard: {e}", file=sys.stderr)
        return
    if outcome == "rolled_back":
        print("bootguard: applied fix rolled back; restarting", file=sys.stderr)
        sys.exit(1)
