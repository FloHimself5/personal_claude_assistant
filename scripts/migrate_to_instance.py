#!/usr/bin/env python3
"""Move this repo's personal files (config.yaml, agents.yaml, .env, data/, workspace/) into an instance
folder ``$JARVIS_ROOT/instances/<name>/`` (root default ~/Jarvis). private/ stays in the repo.

  uv run python scripts/migrate_to_instance.py alice            # dry run: print the plan
  uv run python scripts/migrate_to_instance.py alice --apply    # backup (<root>/backups) + move

Stop the running assistant first. See docs/instances.md."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "src"))

from personal_claude_assistant.core.instance import is_running  # noqa: E402
from personal_claude_assistant.instances import migrate  # noqa: E402
from personal_claude_assistant.instances.home import jarvis_root  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("name", help="instance name, e.g. alice")
    ap.add_argument("--apply", action="store_true", help="really move (default: dry run)")
    ap.add_argument("--repo", type=Path, default=REPO, help=argparse.SUPPRESS)
    ap.add_argument("--root", type=Path, default=None, help="default: $JARVIS_ROOT or ~/Jarvis")
    args = ap.parse_args(argv)
    root = (args.root or jarvis_root()).expanduser().resolve()
    try:
        pl = migrate.plan(args.repo, args.name, root)
    except ValueError as e:
        print(e, file=sys.stderr)
        return 2
    if is_running(args.repo / "data" / "bot.lock"):
        pl.problems.append("the assistant is running from the repo; stop it first")
    print("\n".join(pl.lines()))
    if not args.apply:
        print("\nDry run. Re-run with --apply to back up and move.")
        return 1 if pl.problems else 0
    if pl.problems:
        print("\nNot applied.", file=sys.stderr)
        return 1
    archive = migrate.apply(pl)
    print(f"\nDone. Backup: {archive}")
    print("Next: python3 scripts/install_service.py uninstall   # the old repo-root service")
    print(f"      uv run jarvis-instances start {pl.name}            # installs + starts its launchd job")
    return 0


if __name__ == "__main__":
    sys.exit(main())
