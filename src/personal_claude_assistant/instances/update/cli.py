"""``jarvis-instances update``: dry run, start the detached worker, follow it, read the result later.

Imports stay light here: the parser of every ``jarvis-instances`` command goes through this module."""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any

PACKAGE = Path(__file__).resolve().parents[2]
REPO = PACKAGE.parents[1]
WORKER = "personal_claude_assistant.instances.update.worker"
INTERRUPTED, STILL_RUNNING = 5, 6
START_GRACE = 30.0
"""The worker has this long to take the lock before it counts as dead."""
PASSED_ON = ("PATH", "HOME", "LANG", "SSH_AUTH_SOCK", "XDG_RUNTIME_DIR", "XDG_STATE_HOME", "XDG_CONFIG_HOME",
             "XDG_CACHE_HOME", "XDG_DATA_HOME", "DBUS_SESSION_BUS_ADDRESS", "JARVIS_ROOT")  # fmt: skip
READ_LATER = "read the result with: jarvis-instances update --status"


def add_arguments(p: argparse.ArgumentParser) -> None:
    p.add_argument("--dry-run", action="store_true", help="show version, commits, packages and restarts only")
    p.add_argument("--to", default="", metavar="TAG", help="a version tag or main (default: the newest tag)")
    p.add_argument("--status", action="store_true", help="the running update, or the last result")
    p.add_argument("--rollback", action="store_true", help="undo the last update")
    p.add_argument(
        "--restore-db",
        action="store_true",
        help="with --rollback: also put back databases the update changed (data written since is set aside)",
    )
    p.add_argument("--force", action="store_true", help="don't wait for running agent jobs")
    p.add_argument(
        "--allow-removals", action="store_true", help="accept that packages installed by hand go away"
    )
    p.add_argument(
        "--accept-missing",
        action="append",
        default=[],
        metavar="FEATURE",
        help="this feature may be gone afterwards (repeatable)",
    )
    p.add_argument("--timeout", type=float, default=180, help="seconds to wait for each start check")
    p.add_argument("--quiet", action="store_true", help="only the verdict, no steps")
    p.add_argument("--detach", action="store_true", help="start it and return at once")
    p.add_argument("--repo", type=Path, default=REPO, help="the checkout to update (default: this one)")


def make_host(root: Path, repo: Path, code: Path) -> Any:
    from ..cli import SERVICE_KW, active_jobs, healthy
    from ..home import instance_dir
    from ..service import make_service
    from ..systemd import linger_enabled
    from .machine import on_battery
    from .plan import Host

    kw = {"repo": repo, **SERVICE_KW}
    return Host(
        root=root,
        repo=repo,
        code=code,
        service=lambda inst: make_service(name=inst.name, home=instance_dir(inst.name, root), **kw),
        jobs=active_jobs,
        healthy=healthy,
        battery=on_battery,
        linger=linger_enabled if sys.platform.startswith("linux") else lambda: None,
    )


def user_bus(env: dict[str, str] | None = None) -> None:
    """``systemctl --user`` needs XDG_RUNTIME_DIR, which some ssh sessions lack."""
    env = os.environ if env is None else env  # type: ignore[assignment]
    if sys.platform.startswith("linux") and not env.get("XDG_RUNTIME_DIR"):  # type: ignore[union-attr]
        env["XDG_RUNTIME_DIR"] = f"/run/user/{os.getuid()}"  # type: ignore[index]


def new_folder(root: Path) -> Path:
    from .worker import updates_dir

    top = updates_dir(root)
    top.mkdir(parents=True, exist_ok=True)
    top.chmod(0o700)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    for n in range(100):
        folder = top / (stamp if not n else f"{stamp}-{n:02d}")
        try:
            folder.mkdir(mode=0o700)
            return folder
        except FileExistsError:
            continue
    raise SystemExit("cannot create an update folder")


def launch(root: Path, repo: Path, kind: str, options: dict[str, Any]) -> Path:
    """Start the worker on its own copy of the package, outside this session. Returns its folder."""
    from ..ops import detach_kwargs
    from .worker import write_state

    folder = new_folder(root)
    code = folder / "code"
    shutil.copytree(PACKAGE, code / PACKAGE.name, ignore=shutil.ignore_patterns("__pycache__"))
    write_state(
        folder,
        {"id": folder.name, "kind": kind, "phase": "starting", "options": options,
         "began": datetime.now().isoformat()},
    )  # fmt: skip
    env = {**os.environ, "PYTHONPATH": str(code), "JARVIS_ROOT": str(root), "PYTHONUNBUFFERED": "1"}
    cmd = [str(repo / ".venv/bin/python"), "-m", WORKER, str(root), str(repo), str(folder)]
    if sys.platform.startswith("linux") and (systemd_run := shutil.which("systemd-run")):
        # an own unit: systemd may end everything of the ssh session (or of the service that called us)
        keep = [f"--setenv={k}={env[k]}" for k in (*PASSED_ON, "PYTHONPATH", "PYTHONUNBUFFERED") if k in env]
        keep += [f"--property=Standard{x}=append:{folder / 'worker.log'}" for x in ("Output", "Error")]
        unit = [systemd_run, "--user", "--collect", "--quiet", f"--unit=jarvis-update-{folder.name}", *keep]
        try:
            if subprocess.run([*unit, *cmd], capture_output=True, timeout=20).returncode == 0:
                return folder
        except (OSError, subprocess.TimeoutExpired):
            pass
    with (folder / "worker.log").open("a", encoding="utf-8") as out:
        subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=out, stderr=out, env=env, **detach_kwargs())
    return folder


def _alive(root: Path) -> bool:
    from .worker import lock_of

    lock = lock_of(root)
    if not lock.path.exists():
        return False
    if lock.acquire():
        lock.release()
        return False
    return True


def follow(root: Path, folder: Path, quiet: bool = False, poll: float = 0.5) -> int:
    from .worker import read_state

    shown, began = "", time.monotonic()
    try:
        while True:
            state = read_state(folder)
            if state.get("result"):
                return show(state)
            phase = str(state.get("phase"))
            if phase != shown and not quiet:
                print(f"... {phase}", flush=True)
                shown = phase
            started = phase != "starting" or time.monotonic() - began > START_GRACE
            if started and not _alive(root) and not read_state(folder).get("result"):
                return show(read_state(folder))
            time.sleep(poll)
    except KeyboardInterrupt:
        print(f"\nThe update goes on without this window; {READ_LATER}")
        return STILL_RUNNING


def show(state: dict[str, Any]) -> int:
    """The verdict of a finished update, or what an interrupted one left behind."""
    from .worker import FINAL

    if state.get("result"):
        print("\n".join(state.get("verdict") or []))
        return FINAL.get(str(state["result"]), 4)
    if state.get("changed"):
        print(f"INTERRUPTED at step {state.get('phase')!r}: the code may be half updated.")
        print("go back to the previous version with: jarvis-instances update --rollback")
    else:
        print(f"INTERRUPTED at step {state.get('phase')!r}: nothing was changed, run it again.")
    return INTERRUPTED


def status(root: Path) -> int:
    from .worker import records, updates_dir

    found = [s for _p, s in records(root) if s] if updates_dir(root).is_dir() else []
    if not found:
        print("no update has run here yet")
        return 0
    if _alive(root):
        running = next((s for s in found if not s.get("result")), found[0])
        print(f"RUNNING since {str(running.get('began'))[:16]}: {running.get('phase')}")
        return STILL_RUNNING
    state = next((s for s in found if s.get("result") != "refused"), found[0])
    print(f"{state.get('kind')} of {str(state.get('began'))[:16]}")
    return show(state)


def dry_run(root: Path, repo: Path, args: argparse.Namespace) -> int:
    from .plan import build
    from .worker import last_change, undoable

    if args.rollback:
        found = undoable(root)
        if found is None:
            print("nothing to undo")
            return 1
        rec = found[1]
        names = ", ".join(i["name"] for i in rec.get("instances") or [])
        print(f"would go back from {rec['new_version']} to {rec['prev_version']} and restart: {names}")
        return 0
    os.environ["GIT_OPTIONAL_LOCKS"] = "0"  # `git status` would refresh the index
    host = make_host(root, repo, PACKAGE.parent)
    p = build(host, args.to, force=args.force, allow_removals=args.allow_removals, dry=True)
    if (last := last_change(root)) and not last[1].get("result") and not _alive(root):
        p.problems.append("the last update was interrupted: run update --rollback first")
    if last and last[1].get("result") == "rolled_back" and last[1].get("new") == p.new:
        p.notes.append(f"this version was tried and rolled back: {(last[1].get('verdict') or ['', '?'])[1]}")
    if _alive(root):
        p.problems.append("another update is running")
    print("\n".join(p.lines()))
    print("dry run: nothing was changed" + (", and the update would refuse to start" if p.problems else ""))
    return 1 if p.problems else 0


def run(args: argparse.Namespace, root: Path) -> int:
    from ..service import service_kind

    if service_kind() not in ("systemd", "launchd"):
        print("update works with systemd (Linux) and launchd (macOS) services only", file=sys.stderr)
        return 1
    user_bus()
    repo = args.repo.expanduser().resolve()
    if args.status:
        return status(root)
    if args.restore_db and not args.rollback:
        print("--restore-db only works together with --rollback", file=sys.stderr)
        return 2
    if args.dry_run:
        return dry_run(root, repo, args)
    if not (repo / ".venv/bin/python").exists():
        print("NOT UPDATED: no .venv in the checkout, run uv sync once", file=sys.stderr)
        return 1
    if _alive(root):
        print(f"NOT UPDATED: another update is running; {READ_LATER}")
        return 1
    keys = ("to", "force", "allow_removals", "accept_missing", "timeout", "restore_db")
    options = {k: getattr(args, k) for k in keys}
    try:
        folder = launch(root, repo, "rollback" if args.rollback else "update", options)
    except OSError as e:  # disk full
        print(f"NOT UPDATED, nothing was changed: cannot start: {type(e).__name__}: {str(e)[:200]}")
        return 1
    if args.detach:
        print(f"started; {READ_LATER}")
        return STILL_RUNNING
    return follow(root, folder, args.quiet)
