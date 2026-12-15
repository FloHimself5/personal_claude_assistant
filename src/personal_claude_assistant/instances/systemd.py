"""systemd user unit per Jarvis (Linux): the counterpart of ``launchd.Service`` with the same methods.
Stdlib only.

Classic mode (``name=None``): unit ``personal-claude-assistant.service``, runs in the repo. Instance mode:
``personal-claude-assistant-<name>.service``, own log file, runs in the instance folder with
``JARVIS_HOME`` set. Units live in ``~/.config/systemd/user``; to keep them running without an open
session (headless box) run ``loginctl enable-linger $USER`` once."""

from __future__ import annotations

import os
import shutil
import subprocess
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from .home import HOME_ENV, log_file, unit_name

REPO = Path(__file__).resolve().parents[3]
Runner = Callable[..., subprocess.CompletedProcess[str]]
RUNNING = ("active", "activating", "reloading")
ENTRY = (
    "from personal_claude_assistant import bootguard; bootguard.run(); "
    "from personal_claude_assistant.main import run; run()"
)
LINGER_NOTE = "to keep it running without a login session: loginctl enable-linger $USER"


def _run(*args: str) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(
            ["systemctl", "--user", *args], capture_output=True, text=True, errors="replace"
        )
    except OSError as e:  # no systemd (container, WSL without systemd, …)
        return subprocess.CompletedProcess(args, 127, "", f"systemctl not available ({type(e).__name__})")


def quote(value: str, *, dollar: bool = True) -> str:
    """One unit-file word: double-quoted, with systemd's ``%`` and ``$`` expansions switched off.
    ``dollar=False`` for ``Environment=``: systemd expands ``$`` only in command lines, so ``$$`` would
    stay two characters there."""
    v = value.replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%")
    return f'"{v.replace("$", "$$") if dollar else v}"'


def plain(path: Path | str) -> str:
    """A path for a setting that takes the rest of the line (``WorkingDirectory=``, ``append:``): only
    the ``%`` specifiers need switching off."""
    return str(path).replace("%", "%%")


def linger_enabled(
    user: str | None = None, run: Callable[..., subprocess.CompletedProcess[str]] | None = None
) -> bool | None:
    """Whether ``loginctl enable-linger`` is on for the user (None: loginctl not available)."""
    try:
        r = (run or subprocess.run)(
            ["loginctl", "show-user", user or os.environ.get("USER", ""), "-p", "Linger"],
            capture_output=True,
            text=True,
            errors="replace",
        )
    except OSError:
        return None
    if r.returncode:
        return None
    return "Linger=yes" in r.stdout


def _default_unit_dir() -> Path:
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "systemd" / "user"


@dataclass
class SystemdService:
    name: str | None = None
    """Instance name; None: the classic single service of the repo."""
    home: Path | None = None
    """Working directory (instance folder); default: the repo."""
    repo: Path = REPO
    systemctl: Runner = _run
    unit_dir: Path = field(default_factory=_default_unit_dir)
    kind = "systemd"
    note = LINGER_NOTE

    @property
    def label(self) -> str:
        return unit_name(self.name)

    @property
    def log(self) -> Path:
        return log_file(self.name)

    @property
    def unit_path(self) -> Path:
        return self.unit_dir / self.label

    @property
    def restart_hint(self) -> str:
        return f"systemctl --user restart {self.label}"

    def installed(self) -> bool:
        return self.unit_path.exists()

    def python_binary(self) -> str:
        return str((self.repo / ".venv/bin/python").resolve())

    def build_unit(self, uv: str) -> str:
        workdir = self.home or self.repo
        # systemd user units start with a bare PATH; keep the tools agents' MCP servers need.
        extra = [str(Path(p).parent) for t in ("node", "npx", "claude") if (p := shutil.which(t))]
        local_bin = str(Path.home() / ".local/bin")
        path = os.pathsep.join(
            dict.fromkeys([str(Path(uv).parent), *extra, local_bin, "/usr/local/bin", "/usr/bin", "/bin"])
        )
        env = {"PATH": path, "PYTHONUNBUFFERED": "1"}
        if self.home is not None:
            env[HOME_ENV] = str(self.home)
        who = f" ({self.name})" if self.name else ""
        lines = [
            "[Unit]",
            f"Description=Jarvis personal assistant{who}",
            "After=network-online.target",
            "Wants=network-online.target",
            "",
            "[Service]",
            "Type=notify",  # the app sends READY=1 and watchdog pings (util/sdnotify.py)
            "NotifyAccess=main",
            "WatchdogSec=120",
            f"SyslogIdentifier={self.label.removesuffix('.service')}",
            f"WorkingDirectory={plain(workdir)}",
            *(f"Environment={quote(f'{k}={v}', dollar=False)}" for k, v in env.items()),
            # bootguard first (stdlib only): rolls back a just-applied debugger fix that keeps failing.
            f"ExecStart={quote(str(self.repo / '.venv/bin/python'))} -c {quote(ENTRY)}",
            "Restart=on-failure",  # restart after crashes, not after a clean stop (exit 0)
            "RestartSec=15",
            "TimeoutStopSec=30",
            f"StandardOutput=append:{plain(self.log)}",
            f"StandardError=append:{plain(self.log)}",
            "",
            "[Install]",
            "WantedBy=default.target",
            "",
        ]
        return "\n".join(lines)

    def _state(self) -> dict[str, str]:
        r = self.systemctl("show", self.label, "-p", "LoadState,ActiveState,MainPID,ExecMainStatus,NRestarts")
        if r.returncode:
            return {}
        return dict(line.split("=", 1) for line in r.stdout.splitlines() if "=" in line)

    def loaded(self) -> bool:
        return self._state().get("ActiveState") in RUNNING

    def install(self, uv: str | None = None, *, wait: float = 30) -> str:
        """Write the unit, enable and (re)start it; returns an error text or ""."""
        uv = uv or shutil.which("uv")
        if not uv:
            return "uv not found on PATH"
        if not (self.repo / ".venv/bin/python").exists():
            return "run `uv sync` first"
        self.log.parent.mkdir(parents=True, exist_ok=True)
        self.unit_path.parent.mkdir(parents=True, exist_ok=True)
        self.unit_path.write_text(self.build_unit(uv), encoding="utf-8")
        for args in (("daemon-reload",), ("enable", self.label), ("restart", self.label)):
            r = self.systemctl(*args)
            if r.returncode:
                return f"systemctl {args[0]} failed: {r.stderr.strip()}"
        return ""

    def stop(self) -> None:
        """Stop the unit (it stays enabled; ``start`` runs it again)."""
        self.systemctl("stop", self.label)

    bootout = stop

    def uninstall(self) -> None:
        self.systemctl("disable", "--now", self.label)
        self.unit_path.unlink(missing_ok=True)
        self.systemctl("daemon-reload")

    def enabled(self) -> bool:
        return self.systemctl("is-enabled", self.label).returncode == 0

    def disable(self) -> None:
        self.systemctl("disable", self.label)

    def start(self) -> str:
        if not self.installed():
            return f"not installed ({self.unit_path} missing)"
        r = self.systemctl("start", self.label)
        return r.stderr.strip() if r.returncode else ""

    def restart(self) -> str:
        r = self.systemctl("restart", self.label)
        return r.stderr.strip() if r.returncode else ""

    def status(self) -> dict[str, str]:
        """``state``/``pid``/``last exit code``/``runs`` like the launchd service ({} when not loaded)."""
        st = self._state()
        if not st or st.get("LoadState") != "loaded":
            return {}
        out = {"state": st.get("ActiveState", "?")}
        if st.get("MainPID", "0") != "0":
            out["pid"] = st["MainPID"]
        if "ExecMainStatus" in st:
            out["last exit code"] = st["ExecMainStatus"]
        if "NRestarts" in st:
            out["runs"] = st["NRestarts"]
        return out
