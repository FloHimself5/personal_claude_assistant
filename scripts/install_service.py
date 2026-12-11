#!/usr/bin/env python3
"""Install the assistant (classic mode: the repo itself) as a service that starts at login and restarts
after a crash: a macOS LaunchAgent, a systemd user unit on Linux, or a Task Scheduler task on Windows.
Several instances: use ``jarvis-instances`` instead (docs/instances.md).

  python3 scripts/install_service.py            # install (or update) and start
  python3 scripts/install_service.py uninstall  # stop and remove
  python3 scripts/install_service.py status

Restart after a code change (macOS):  launchctl kickstart -k gui/$(id -u)/com.personal-claude-assistant.bot
                             (Linux):  systemctl --user restart personal-claude-assistant.service
                           (Windows):  schtasks /End /TN personal-claude-assistant, then schtasks /Run /TN …
Logs: ~/Library/Logs/personal-claude-assistant.log (macOS), ~/.local/state/… (Linux), %LOCALAPPDATA%
(Windows). Stdlib only.
"""

from __future__ import annotations

import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "src"))

from personal_claude_assistant.instances.launchd import Service  # noqa: E402
from personal_claude_assistant.instances.service import make_service, service_kind  # noqa: E402

SERVICE = make_service(repo=REPO) if service_kind() else make_service()
LABEL = SERVICE.label
PLIST = next((p for a in ("plist_path", "unit_path", "task_path") if (p := getattr(SERVICE, a, None))), None)
LOG = SERVICE.log


def build_plist(uv: str, repo: Path = REPO) -> dict:
    return Service(repo=repo).build_plist(uv)


def python_binary(repo: Path = REPO) -> str:
    return Service(repo=repo).python_binary()


def install() -> None:
    if err := SERVICE.install():
        sys.exit(err)
    print(f"installed {PLIST}\nrestart: {SERVICE.restart_hint}")
    if SERVICE.kind == "launchd":
        print(f"if it exits with code 78, give Full Disk Access to: {python_binary()}")
    elif SERVICE.note:
        print(SERVICE.note)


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
