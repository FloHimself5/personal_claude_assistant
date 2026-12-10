#!/usr/bin/env python3
"""Install the assistant as a macOS LaunchAgent: starts at login, restarts after a crash.

  python3 scripts/install_service.py            # install (or update) and start
  python3 scripts/install_service.py uninstall  # stop and remove
  python3 scripts/install_service.py status

Restart after a code change:  launchctl kickstart -k gui/$(id -u)/<LABEL>
Logs go to ~/Library/Logs/personal-claude-assistant.log. Stdlib only.
"""

from __future__ import annotations

import os
import plistlib
import shutil
import subprocess
import sys
import time
from pathlib import Path

LABEL = "com.personal-claude-assistant.bot"
REPO = Path(__file__).resolve().parent.parent
PLIST = Path.home() / "Library/LaunchAgents" / f"{LABEL}.plist"
DOMAIN = f"gui/{os.getuid()}"
LOG = Path.home() / "Library/Logs/personal-claude-assistant.log"


def _launchctl(*args: str, check: bool = False) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["launchctl", *args], capture_output=True, text=True, check=check)


def build_plist(uv: str, repo: Path = REPO) -> dict:
    # launchd opens these before our process runs; paths under ~/Documents fail there (EX_CONFIG),
    # so the log lives in ~/Library/Logs and the process changes into the repo itself.
    log = str(LOG)
    # launchd starts with a bare PATH; keep the tools that agents' MCP servers need (node/npx from nvm etc.).
    extra = [str(Path(p).parent) for t in ("node", "npx", "claude") if (p := shutil.which(t))]
    path = os.pathsep.join(
        dict.fromkeys(
            [str(Path(uv).parent), *extra, "/opt/homebrew/bin", "/usr/local/bin", "/usr/bin", "/bin"]
        )
    )
    return {
        "Label": LABEL,
        # Run the venv entry point directly: macOS privacy checks (e.g. a repo under ~/Documents) then
        # apply to the venv's Python, which can be granted Full Disk Access (see `python_binary`).
        "ProgramArguments": [
            str(repo / ".venv/bin/python"),
            "-c",
            # bootguard first (stdlib only): rolls back a just-applied debugger fix that keeps failing,
            # even when the new code crashes on import.
            f"import os; os.chdir({str(repo)!r}); from personal_claude_assistant import bootguard; "
            "bootguard.run(); from personal_claude_assistant.main import run; run()",
        ],
        "EnvironmentVariables": {"PATH": path, "PYTHONUNBUFFERED": "1"},
        "RunAtLoad": True,
        # Restart after crashes, but not after a clean stop (exit 0).
        "KeepAlive": {"SuccessfulExit": False},
        "ThrottleInterval": 15,
        "ExitTimeOut": 30,  # time for graceful shutdown before SIGKILL
        "ProcessType": "Interactive",
        "StandardOutPath": log,
        "StandardErrorPath": log,
    }


def install() -> None:
    uv = shutil.which("uv")
    if not uv:
        sys.exit("uv not found on PATH")
    if not (REPO / ".venv/bin/assistant").exists():
        sys.exit("run `uv sync` first")
    LOG.parent.mkdir(parents=True, exist_ok=True)
    PLIST.parent.mkdir(parents=True, exist_ok=True)
    _launchctl("bootout", f"{DOMAIN}/{LABEL}")
    for _ in range(60):  # bootout is asynchronous; bootstrap fails (EIO) while the old job still exists
        if _launchctl("print", f"{DOMAIN}/{LABEL}").returncode:
            break
        time.sleep(0.5)
    PLIST.write_bytes(plistlib.dumps(build_plist(uv)))
    r = _launchctl("bootstrap", DOMAIN, str(PLIST))
    if r.returncode:
        sys.exit(f"launchctl bootstrap failed: {r.stderr.strip()}")
    print(f"installed {PLIST}\nrestart: launchctl kickstart -k {DOMAIN}/{LABEL}")
    print(f"if it exits with code 78, give Full Disk Access to: {python_binary()}")


def python_binary(repo: Path = REPO) -> str:
    return str((repo / ".venv/bin/python").resolve())


def uninstall() -> None:
    _launchctl("bootout", f"{DOMAIN}/{LABEL}")
    PLIST.unlink(missing_ok=True)
    print("removed")


def status() -> None:
    r = _launchctl("print", f"{DOMAIN}/{LABEL}")
    if r.returncode:
        print("not installed")
        return
    for line in r.stdout.splitlines():
        if any(k in line for k in ("state =", "pid =", "last exit code", "runs =")):
            print(line.strip())


if __name__ == "__main__":
    {"install": install, "uninstall": uninstall, "status": status}[(sys.argv[1:] or ["install"])[0]]()
