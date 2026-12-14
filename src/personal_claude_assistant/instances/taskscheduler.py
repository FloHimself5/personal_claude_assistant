"""Windows Task Scheduler task per Jarvis: the counterpart of ``launchd.Service`` and
``systemd.SystemdService`` with the same methods. Stdlib only. **Tested with fakes, not yet run on Windows.**

Classic mode (``name=None``): task ``personal-claude-assistant``, runs in the repo. Instance mode:
``personal-claude-assistant-<name>``, own log file, runs in the instance folder with ``JARVIS_HOME`` set.
The task starts at logon of the installing user, runs with that user's rights (so the Claude login is found)
and is restarted by the scheduler after a failure. Its definition is kept as XML next to the logs.

Differences from the other two: the scheduler has no environment or log settings, so the start code sets
``JARVIS_HOME`` and sends stdout/stderr to the log itself; and "stop" ends the process without a graceful
shutdown (``schtasks /End``)."""

from __future__ import annotations

import os
import shutil
import subprocess
import time
import xml.etree.ElementTree as ET
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from ..util.osinfo import log_root
from .home import HOME_ENV, log_file, task_name

REPO = Path(__file__).resolve().parents[3]
Runner = Callable[..., subprocess.CompletedProcess[str]]
XMLNS = "http://schemas.microsoft.com/windows/2004/02/mit/task"
RESTART_EVERY = "PT1M"
RESTART_COUNT = 999


def _run(*argv: str) -> subprocess.CompletedProcess[str]:
    try:
        # errors="replace": localized schtasks text comes in the console code page, which the default
        # (ANSI) decoding cannot always read; a strict decode would raise instead of showing the message.
        return subprocess.run(list(argv), capture_output=True, text=True, errors="replace")
    except OSError as e:  # not Windows, or the tool is missing
        return subprocess.CompletedProcess(argv, 127, "", f"{argv[0]} not available ({type(e).__name__})")


def py_literal(value: str) -> str:
    """A Python string literal without double quotes, so the code fits in one ``-c "…"`` argument."""
    v = value.replace("\\", "\\\\").replace("'", "\\'").replace('"', "\\x22")
    return f"'{v}'"


def _default_task_dir() -> Path:
    return log_root().expanduser() / "personal-claude-assistant"


def _default_user() -> str:
    """``DOMAIN\\user`` of the current session ("" when unknown: the scheduler then takes the caller)."""
    user, domain = os.environ.get("USERNAME", ""), os.environ.get("USERDOMAIN", "")
    return f"{domain}\\{user}" if user and domain else user


@dataclass
class TaskSchedulerService:
    name: str | None = None
    """Instance name; None: the classic single service of the repo."""
    home: Path | None = None
    """Working directory (instance folder); default: the repo."""
    repo: Path = REPO
    run: Runner = _run
    """Runs one command line (``schtasks …`` or ``powershell …``); tests pass a fake."""
    task_dir: Path = field(default_factory=_default_task_dir)
    user: str = field(default_factory=_default_user)
    sleep: Callable[[float], None] = time.sleep
    kind = "taskscheduler"

    @property
    def label(self) -> str:
        return task_name(self.name)

    @property
    def log(self) -> Path:
        return log_file(self.name)

    @property
    def task_path(self) -> Path:
        return self.task_dir / f"{self.label}.xml"

    @property
    def note(self) -> str:
        return f"it starts when you log on; see it with: schtasks /Query /TN {self.label}"

    @property
    def restart_hint(self) -> str:
        return f"schtasks /End /TN {self.label}, then schtasks /Run /TN {self.label}"

    def installed(self) -> bool:
        return self.task_path.exists()

    def python_binary(self) -> str:
        """The venv's ``pythonw.exe`` (no console window), else ``python.exe``."""
        scripts = self.repo / ".venv" / "Scripts"
        windowless = scripts / "pythonw.exe"
        return str(windowless if windowless.exists() else scripts / "python.exe")

    def entry_code(self) -> str:
        """What the task runs with ``-c``: set the instance, open the log, then bootguard and the app."""
        workdir = self.home or self.repo
        parts = ["import os, sys"]
        if self.home is not None:
            parts.append(f"os.environ[{py_literal(HOME_ENV)}] = {py_literal(str(self.home))}")
        parts += [
            f"os.chdir({py_literal(str(workdir))})",
            # no console under pythonw.exe: without this, output is lost (stdout and stderr are None)
            f"sys.stdout = sys.stderr = open({py_literal(str(self.log))}, 'a', buffering=1, "
            "encoding='utf-8', errors='replace')",
            # bootguard first (stdlib only): rolls back a just-applied debugger fix that keeps failing.
            "from personal_claude_assistant import bootguard",
            "bootguard.run()",
            "from personal_claude_assistant.main import run",
            "run()",
        ]
        return "; ".join(parts)

    def build_xml(self) -> str:
        who = f" ({self.name})" if self.name else ""
        task = ET.Element("Task", {"version": "1.2", "xmlns": XMLNS})

        def add(parent: ET.Element, tag: str, text: str | None = None, **attrs: str) -> ET.Element:
            el = ET.SubElement(parent, tag, attrs)
            el.text = text
            return el

        add(add(task, "RegistrationInfo"), "Description", f"Jarvis personal assistant{who}")
        trigger = add(add(task, "Triggers"), "LogonTrigger")
        add(trigger, "Enabled", "true")
        principal = add(add(task, "Principals"), "Principal", id="Author")
        if self.user:
            add(trigger, "UserId", self.user)
            add(principal, "UserId", self.user)
        add(principal, "LogonType", "InteractiveToken")  # the user's own session: no stored password
        add(principal, "RunLevel", "LeastPrivilege")
        settings = add(task, "Settings")
        add(settings, "MultipleInstancesPolicy", "IgnoreNew")
        add(settings, "DisallowStartIfOnBatteries", "false")
        add(settings, "StopIfGoingOnBatteries", "false")
        add(settings, "StartWhenAvailable", "true")
        add(settings, "ExecutionTimeLimit", "PT0S")  # no limit (the default stops a task after 3 days)
        restart = add(settings, "RestartOnFailure")  # after a crash, not after a clean stop (exit 0)
        add(restart, "Interval", RESTART_EVERY)
        add(restart, "Count", str(RESTART_COUNT))
        action = add(add(task, "Actions", Context="Author"), "Exec")
        add(action, "Command", self.python_binary())
        add(action, "Arguments", f'-c "{self.entry_code()}"')
        add(action, "WorkingDirectory", str(self.home or self.repo))
        ET.indent(task)
        return '<?xml version="1.0" encoding="UTF-16"?>\n' + ET.tostring(task, encoding="unicode") + "\n"

    def _schtasks(self, verb: str, *args: str) -> subprocess.CompletedProcess[str]:
        return self.run("schtasks", f"/{verb}", "/TN", self.label, *args)

    def _state(self) -> dict[str, str]:
        # PowerShell, because `schtasks /Query` prints its field names and states in the display language.
        script = (
            f"$t = Get-ScheduledTask -TaskName '{self.label}' -ErrorAction Stop; "
            "$i = $t | Get-ScheduledTaskInfo; "
            "'state=' + $t.State; 'last exit code=' + $i.LastTaskResult"
        )
        r = self.run("powershell", "-NoProfile", "-NonInteractive", "-Command", script)
        if r.returncode:
            return {}
        return dict(line.strip().split("=", 1) for line in r.stdout.splitlines() if "=" in line)

    def loaded(self) -> bool:
        return self._state().get("state", "").lower() == "running"

    def _end(self, wait: float = 30) -> None:
        """End the running task and wait until the scheduler reports it stopped (a new run is ignored
        while the old one counts as running)."""
        self._schtasks("End")
        deadline = time.monotonic() + wait
        while self.loaded() and time.monotonic() < deadline:
            self.sleep(0.5)

    def install(self, uv: str | None = None, *, wait: float = 30) -> str:
        """Write the task XML, register it and (re)start it; returns an error text or ""."""
        if not shutil.which("schtasks"):
            return "schtasks not found (Task Scheduler is part of Windows)"
        if not (self.repo / ".venv" / "Scripts" / "python.exe").exists():
            return "run `uv sync` first"
        self.log.parent.mkdir(parents=True, exist_ok=True)
        self.task_path.parent.mkdir(parents=True, exist_ok=True)
        self.task_path.write_text(self.build_xml(), encoding="utf-16")
        self._end(wait)
        for verb, args in (("Create", ("/XML", str(self.task_path), "/F")), ("Run", ())):
            r = self._schtasks(verb, *args)
            if r.returncode:
                return f"schtasks /{verb} failed: {r.stderr.strip()}"
        return ""

    def stop(self) -> None:
        """End the process (the task stays registered; ``start`` or the next logon runs it again)."""
        self._end()

    bootout = stop

    def uninstall(self) -> None:
        self._end()
        self._schtasks("Delete", "/F")
        self.task_path.unlink(missing_ok=True)

    def start(self) -> str:
        if not self.installed():
            return f"not installed ({self.task_path} missing)"
        r = self._schtasks("Run")
        return r.stderr.strip() if r.returncode else ""

    def restart(self) -> str:
        self._end()
        return self.start()

    def status(self) -> dict[str, str]:
        """``state``/``last exit code`` like the other services ({} when the task is not registered)."""
        st = self._state()
        if "state" not in st:
            return {}
        return {k: (v.lower() if k == "state" else v) for k, v in st.items()}
