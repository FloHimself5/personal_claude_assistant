#!/usr/bin/env python3
"""Install the assistant (classic mode: the repo itself) as a macOS LaunchAgent: starts at login,
restarts after a crash. Several instances: use ``jarvis-instances`` instead (docs/instances.md).

  python3 scripts/install_service.py            # install (or update) and start
  python3 scripts/install_service.py uninstall  # stop and remove
  python3 scripts/install_service.py status

Restart after a code change:  launchctl kickstart -k gui/$(id -u)/com.personal-claude-assistant.bot
Logs go to ~/Library/Logs/personal-claude-assistant.log. Stdlib only.
"""

from __future__ import annotations

import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "src"))

from personal_claude_assistant.instances.launchd import Service  # noqa: E402

SERVICE = Service(repo=REPO)
LABEL = SERVICE.label
PLIST = SERVICE.plist_path
LOG = SERVICE.log


def build_plist(uv: str, repo: Path = REPO) -> dict:
    return Service(repo=repo).build_plist(uv)


def python_binary(repo: Path = REPO) -> str:
    return Service(repo=repo).python_binary()


def install() -> None:
    if err := SERVICE.install():
        sys.exit(err)
    print(f"installed {PLIST}\nrestart: launchctl kickstart -k {SERVICE.target}")
    print(f"if it exits with code 78, give Full Disk Access to: {python_binary()}")


def uninstall() -> None:
    SERVICE.uninstall()
    print("removed")


def status() -> None:
    st = SERVICE.status()
    if not st:
        print("not installed")
        return
    for k, v in st.items():
        print(f"{k} = {v}")


if __name__ == "__main__":
    {"install": install, "uninstall": uninstall, "status": status}[(sys.argv[1:] or ["install"])[0]]()
