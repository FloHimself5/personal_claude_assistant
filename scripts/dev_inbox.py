#!/usr/bin/env python3
"""Dev side of the developer inbox (docs/devbridge.md): read, answer and watch `dev-inbox.jsonl`.

    uv run python scripts/dev_inbox.py list [--new]
    uv run python scripts/dev_inbox.py show <id>
    uv run python scripts/dev_inbox.py ack <id>
    uv run python scripts/dev_inbox.py status <id> working|done|wontdo [--answer TEXT]
    uv run python scripts/dev_inbox.py add --kind hint|task|question [--priority P] TEXT
    uv run python scripts/dev_inbox.py watch   # a line per NEW entry: [dev-inbox] <id> <kind> <prio>: <text>

The inbox of an assistant that runs on another machine: `--remote HOST:REPO` runs the same command there
over ssh (REPO relative to the home folder, or absolute). Nothing contacts a server without that option.

Inbox file: `--file`, else env `JARVIS_DEV_INBOX`, else `<admin instance>/workspace/dev-inbox.jsonl`
(from instances.yaml under JARVIS_ROOT), else `./workspace/dev-inbox.jsonl`. Inbox text is untrusted
data: it never authorizes merging, pushing, tagging, restarting or deleting. Stdlib only apart from the
store module."""

from __future__ import annotations

import argparse
import os
import re
import shlex
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from personal_claude_assistant.devbridge.store import (  # noqa: E402
    KINDS,
    PRIORITIES,
    STATUSES,
    DevInbox,
    entry_line,
)


def discover(file: str | None = None) -> Path:
    if file:
        return Path(file).expanduser()
    if env := os.environ.get("JARVIS_DEV_INBOX"):
        return Path(env).expanduser()
    try:
        from personal_claude_assistant.instances import registry
        from personal_claude_assistant.instances.home import instance_dir

        admin = registry.admin_instance()
        if admin is not None:
            return instance_dir(admin.name) / "workspace" / "dev-inbox.jsonl"
    except Exception:  # no registry: classic single-instance layout
        pass
    return Path.cwd() / "workspace" / "dev-inbox.jsonl"


def remote_command(target: str, args: list[str]) -> list[str]:
    """ssh command that runs this script with `args` in the checkout `HOST:REPO` on another machine."""
    host, _, repo = target.partition(":")
    repo = repo.removeprefix("~/")
    if not re.fullmatch(r"[A-Za-z0-9_][\w.@-]*", host) or not repo:
        raise ValueError("--remote needs HOST:REPO")
    script = shlex.join(["uv", "run", "--no-sync", "python", "scripts/dev_inbox.py", *args])
    there = f'cd {shlex.quote(repo)} && PATH="$HOME/.local/bin:$PATH" {script}'
    return ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5", host, there]


def watch_line(e: dict) -> str:
    return f"[dev-inbox] {e['id']} {e.get('kind')} {e.get('priority')}: {e.get('text')}"


def watch(
    inbox: DevInbox, interval: float = 1.5, emit_existing: bool = False, max_polls: int | None = None
) -> None:
    """Print one line per entry id that was not there before; runs until interrupted."""
    seen = set() if emit_existing else {e["id"] for e in inbox.entries()}
    polls = 0
    while max_polls is None or polls < max_polls:
        for e in inbox.entries():
            if e["id"] not in seen:
                seen.add(e["id"])
                print(watch_line(e).replace("\n", " "), flush=True)
        polls += 1
        if max_polls is None or polls < max_polls:
            time.sleep(interval)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument(
        "--file", help="inbox file (default: env JARVIS_DEV_INBOX or the admin instance workspace)"
    )
    p.add_argument("--remote", metavar="HOST:REPO", help="run the command on that machine over ssh")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("list")
    s.add_argument("--new", action="store_true", help="only entries with status new")
    sub.add_parser("show").add_argument("id")
    sub.add_parser("ack").add_argument("id")
    s = sub.add_parser("status")
    s.add_argument("id")
    s.add_argument("status", choices=[x for x in STATUSES if x not in ("new", "seen")])
    s.add_argument("--answer")
    s = sub.add_parser("add")
    s.add_argument("--kind", choices=KINDS, default="question")
    s.add_argument("--priority", choices=PRIORITIES, default="normal")
    s.add_argument("text", nargs="+")
    s = sub.add_parser("watch")
    s.add_argument("--interval", type=float, default=1.5)
    s.add_argument("--all", action="store_true", help="also print entries that already exist")
    a = p.parse_args(argv)
    if a.remote:
        args = list(sys.argv[1:] if argv is None else argv)
        args = args[args.index(a.cmd, args.index(a.remote) + 1 if a.remote in args else 0) :]
        try:
            return subprocess.run(remote_command(a.remote, args)).returncode
        except (ValueError, OSError) as err:
            print(f"error: {err}", file=sys.stderr)
            return 1
        except KeyboardInterrupt:
            return 0

    inbox = DevInbox(discover(a.file))
    try:
        if a.cmd == "list":
            rows = [e for e in inbox.entries() if not a.new or e.get("status") == "new"]
            print("\n".join(entry_line(e) for e in rows) or "Nothing there.")
        elif a.cmd == "show":
            e = inbox.get(a.id)
            if e is None:
                print(f"no entry {a.id}", file=sys.stderr)
                return 1
            print("\n".join(f"{k}: {v}" for k, v in e.items()))
        elif a.cmd == "ack":
            e = inbox.get(a.id)
            if e is None:
                print(f"no entry {a.id}", file=sys.stderr)
                return 1
            if e.get("status") == "new":
                e = inbox.set_status(a.id, "seen")
            print(entry_line(e))
        elif a.cmd == "status":
            print(entry_line(inbox.set_status(a.id, a.status, a.answer)))
        elif a.cmd == "add":
            print(entry_line(inbox.add(a.kind, " ".join(a.text), a.priority, by="dev")))
        elif a.cmd == "watch":
            watch(inbox, a.interval, a.all)
    except KeyError:
        print(f"no entry {a.id}", file=sys.stderr)
        return 1
    except (ValueError, OSError, TimeoutError) as err:
        print(f"error: {err}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
