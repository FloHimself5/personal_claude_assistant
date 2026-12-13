"""macOS LaunchAgent per Jarvis: plist, install/uninstall/status, start/stop. Stdlib only (also used by
``scripts/install_service.py`` with system Python).

Classic mode (``name=None``): label ``com.personal-claude-assistant.bot``, runs in the repo. Instance
mode: label ``com.personal-claude-assistant.<name>``, own log file, runs in the instance folder with
``JARVIS_HOME`` set."""

from __future__ import annotations

import os
import plistlib
import shutil
import subprocess
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from .home import HOME_ENV, label, log_file

REPO = Path(__file__).resolve().parents[3]
Runner = Callable[..., subprocess.CompletedProcess[str]]


def _run(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["launchctl", *args], capture_output=True, text=True, errors="replace")


@dataclass
class Service:
    name: str | None = None
    """Instance name; None: the classic single service of the repo."""
    home: Path | None = None
    """Working directory (instance folder); default: the repo."""
    repo: Path = REPO
    launchctl: Runner = _run
    agents_dir: Path = Path.home() / "Library/LaunchAgents"
    kind = "launchd"
    note = ""

    @property
    def label(self) -> str:
        return label(self.name)

    @property
    def log(self) -> Path:
        return log_file(self.name)

    @property
    def plist_path(self) -> Path:
        return self.agents_dir / f"{self.label}.plist"

    @property
    def domain(self) -> str:
        return f"gui/{os.getuid()}"

    @property
    def target(self) -> str:
        return f"{self.domain}/{self.label}"

    def build_plist(self, uv: str) -> dict:
        # launchd opens the log before our process runs; paths under ~/Documents fail there (EX_CONFIG),
        # so the log lives in ~/Library/Logs and the process changes into its folder itself.
        log = str(self.log)
        workdir = self.home or self.repo
        # launchd starts with a bare PATH; keep the tools agents' MCP servers need (node/npx from nvm etc.).
        extra = [str(Path(p).parent) for t in ("node", "npx", "claude") if (p := shutil.which(t))]
        path = os.pathsep.join(
            dict.fromkeys(
                [str(Path(uv).parent), *extra, "/opt/homebrew/bin", "/usr/local/bin", "/usr/bin", "/bin"]
            )
        )
        env = {"PATH": path, "PYTHONUNBUFFERED": "1"}
        if self.home is not None:
            env[HOME_ENV] = str(self.home)
        return {
            "Label": self.label,
            # Run the venv entry point directly: macOS privacy checks (e.g. a repo under ~/Documents) then
            # apply to the venv's Python, which can be granted Full Disk Access (see `python_binary`).
            "ProgramArguments": [
                str(self.repo / ".venv/bin/python"),
                "-c",
                # bootguard first (stdlib only): rolls back a just-applied debugger fix that keeps failing,
                # even when the new code crashes on import.
                f"import os; os.chdir({str(workdir)!r}); from personal_claude_assistant import bootguard; "
                "bootguard.run(); from personal_claude_assistant.main import run; run()",
            ],
            "EnvironmentVariables": env,
            "RunAtLoad": True,
            # Restart after crashes, but not after a clean stop (exit 0).
            "KeepAlive": {"SuccessfulExit": False},
            "ThrottleInterval": 15,
            "ExitTimeOut": 30,  # time for graceful shutdown before SIGKILL
            "ProcessType": "Interactive",
            "StandardOutPath": log,
            "StandardErrorPath": log,
        }

    @property
    def restart_hint(self) -> str:
        return f"launchctl kickstart -k {self.target}"

    def installed(self) -> bool:
        return self.plist_path.exists()

    def python_binary(self) -> str:
        return str((self.repo / ".venv/bin/python").resolve())

    def loaded(self) -> bool:
        return self.launchctl("print", self.target).returncode == 0

    def install(self, uv: str | None = None, *, wait: float = 30) -> str:
        """Write the plist and (re)load it; returns an error text or ""."""
        uv = uv or shutil.which("uv")
        if not uv:
            return "uv not found on PATH"
        if not (self.repo / ".venv/bin/python").exists():
            return "run `uv sync` first"
        self.log.parent.mkdir(parents=True, exist_ok=True)
        self.plist_path.parent.mkdir(parents=True, exist_ok=True)
        self.bootout(wait=wait)
        self.plist_path.write_bytes(plistlib.dumps(self.build_plist(uv)))
        r = self.launchctl("bootstrap", self.domain, str(self.plist_path))
        return f"launchctl bootstrap failed: {r.stderr.strip()}" if r.returncode else ""

    def bootout(self, *, wait: float = 30) -> None:
        self.launchctl("bootout", self.target)
        deadline = time.monotonic() + wait
        while time.monotonic() < deadline:  # asynchronous; bootstrap fails (EIO) while the old job exists
            if not self.loaded():
                return
            time.sleep(0.5)

    def stop(self) -> None:
        """Unload the job (the plist stays; ``start`` loads it again)."""
        self.bootout()

    def uninstall(self) -> None:
        self.bootout()
        self.plist_path.unlink(missing_ok=True)

    def start(self) -> str:
        if not self.loaded():
            if not self.plist_path.exists():
                return f"not installed ({self.plist_path} missing)"
            r = self.launchctl("bootstrap", self.domain, str(self.plist_path))
            return f"launchctl bootstrap failed: {r.stderr.strip()}" if r.returncode else ""
        r = self.launchctl("kickstart", self.target)
        return r.stderr.strip() if r.returncode else ""

    def restart(self) -> str:
        r = self.launchctl("kickstart", "-k", self.target)
        return r.stderr.strip() if r.returncode else ""

    def status(self) -> dict[str, str]:
        """``state``/``pid``/``last exit code`` from ``launchctl print`` ({} when not loaded)."""
        r = self.launchctl("print", self.target)
        if r.returncode:
            return {}
        out: dict[str, str] = {}
        for line in r.stdout.splitlines():
            key, sep, value = line.strip().partition(" = ")
            if sep and key in ("state", "pid", "last exit code", "runs") and key not in out:
                out[key] = value.strip()
        return out
