"""Platform switches: OS info, file locks, service managers (launchd/systemd/Task Scheduler/none),
speech-to-text backend, keyring fallback, stop signals and the doctor's Platform check. Fakes only."""

from __future__ import annotations

import asyncio
import os
import signal
import subprocess
import sys
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from personal_claude_assistant.config import KeychainItem, MailListenerConfig, MediaConfig, Settings
from personal_claude_assistant.debugger.service import WINDOWS_RESTART, launchd_restart, restart_command
from personal_claude_assistant.doctor.platform import check_platform, clock_mismatch, platform_report
from personal_claude_assistant.instances import cli
from personal_claude_assistant.instances.home import (
    instance_for_label,
    log_file,
    task_name,
    unit_for_label,
    unit_name,
)
from personal_claude_assistant.instances.launchd import Service
from personal_claude_assistant.instances.service import NO_SERVICE_HINT, NoService, make_service, service_kind
from personal_claude_assistant.instances.systemd import SystemdService, quote
from personal_claude_assistant.instances.taskscheduler import TaskSchedulerService, py_literal
from personal_claude_assistant.mail_listener.imap import PasswordError, resolve_password
from personal_claude_assistant.media import transcribe
from personal_claude_assistant.util import filelock
from personal_claude_assistant.util.osinfo import in_container, is_apple_silicon, log_root, os_name
from personal_claude_assistant.wiring.run import install_stop_signals

# --- OS info ------------------------------------------------------------------------------------


def test_os_name_and_apple_silicon():
    assert [os_name(p) for p in ("darwin", "linux", "win32", "freebsd14")] == [
        "macos",
        "linux",
        "windows",
        "other",
    ]
    assert is_apple_silicon("darwin", "arm64")
    assert not is_apple_silicon("darwin", "x86_64") and not is_apple_silicon("linux", "arm64")


def test_log_root_per_os():
    assert log_root("darwin", {}) == Path("~/Library/Logs")
    assert log_root("linux", {}) == Path("~/.local/state")
    assert log_root("linux", {"XDG_STATE_HOME": "/state"}) == Path("/state")
    assert log_root("win32", {"LOCALAPPDATA": "C:/Users/x/AppData/Local"}) == Path("C:/Users/x/AppData/Local")
    assert log_file("bob").name == "personal-claude-assistant-bob.log"


def test_in_container_env():
    assert in_container({"JARVIS_CONTAINER": "1"})


# --- file locks ---------------------------------------------------------------------------------


def test_filelock_excludes_second_holder(tmp_path):
    a = os.open(tmp_path / "x.lock", os.O_RDWR | os.O_CREAT)
    b = os.open(tmp_path / "x.lock", os.O_RDWR)
    try:
        assert filelock.try_lock(a)
        assert not filelock.try_lock(b) and not filelock.try_lock(b, shared=True)
        filelock.unlock(a)
        assert filelock.try_lock(b)
    finally:
        os.close(a)
        os.close(b)


def test_filelock_windows_path_uses_msvcrt(tmp_path, monkeypatch):
    calls: list[tuple[int, int]] = []
    at: list[int] = []
    held: set[str] = set()

    def locking(fd: int, mode: int, nbytes: int) -> None:
        calls.append((mode, nbytes))
        at.append(os.lseek(fd, 0, os.SEEK_CUR))
        if mode == 2:  # LK_NBLCK
            if "x" in held:
                raise OSError("locked")
            held.add("x")
        else:
            held.discard("x")

    monkeypatch.setattr(filelock, "fcntl", None)
    monkeypatch.setitem(sys.modules, "msvcrt", SimpleNamespace(locking=locking, LK_NBLCK=2, LK_UNLCK=0))
    fd = os.open(tmp_path / "w.lock", os.O_RDWR | os.O_CREAT)
    try:
        assert filelock.try_lock(fd) and not filelock.try_lock(fd, shared=True)
        filelock.unlock(fd)
        assert filelock.try_lock(fd)
        # the byte lock is mandatory on Windows: it lies far behind the content, so a reader of the file is
        # never shut out; the position is back at the start and the file has not grown
        assert set(at) == {filelock.WINDOWS_LOCK_OFFSET} and filelock.WINDOWS_LOCK_OFFSET >= 1 << 30
        assert os.lseek(fd, 0, os.SEEK_CUR) == 0 and os.fstat(fd).st_size == 0
    finally:
        os.close(fd)
    assert calls[0] == (2, 1) and (0, 1) in calls


# --- service managers ---------------------------------------------------------------------------


class FakeSystemctl:
    """Records calls; ``show`` reports the state set by enable/start/stop."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, ...]] = []
        self.active: set[str] = set()
        self.known: set[str] = set()
        self.fail: str | None = None

    def __call__(self, *args: str) -> subprocess.CompletedProcess[str]:
        self.calls.append(args)
        if args[0] == self.fail:
            return subprocess.CompletedProcess(args, 1, "", "boom")
        unit = args[-1] if len(args) > 1 else ""
        if args[0] == "show":
            unit = args[1]
            state = "active" if unit in self.active else "inactive"
            load = "loaded" if unit in self.known else "not-found"
            pid = "4242" if unit in self.active else "0"
            out = f"LoadState={load}\nActiveState={state}\nMainPID={pid}\nExecMainStatus=0\nNRestarts=1\n"
            return subprocess.CompletedProcess(args, 0, out, "")
        if args[0] == "enable":
            self.known.add(unit)
        if args[0] in ("start", "restart"):
            self.active.add(unit)
        if args[0] in ("stop", "disable"):
            self.active.discard(unit)
        return subprocess.CompletedProcess(args, 0, "", "")


def _repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    (repo / ".venv/bin").mkdir(parents=True)
    (repo / ".venv/bin/python").write_text("")
    return repo


def test_service_kind_and_factory(tmp_path):
    kinds = [service_kind(p) for p in ("darwin", "linux", "win32", "freebsd14")]
    assert kinds == ["launchd", "systemd", "taskscheduler", None]
    assert isinstance(make_service("bob", tmp_path, platform="darwin"), Service)
    assert isinstance(make_service("bob", tmp_path, platform="linux"), SystemdService)
    assert isinstance(make_service("bob", tmp_path, platform="win32"), TaskSchedulerService)
    none = make_service("bob", tmp_path, platform="freebsd14")
    assert isinstance(none, NoService)
    assert none.install() == NO_SERVICE_HINT and none.start() == NO_SERVICE_HINT
    assert none.status() == {} and not none.loaded() and none.installed()


def test_unit_names():
    assert unit_name(None) == "personal-claude-assistant.service"
    assert unit_name("bob") == "personal-claude-assistant-bob.service"
    assert unit_for_label("com.personal-claude-assistant.bot") == unit_name(None)
    assert unit_for_label("com.personal-claude-assistant.bob") == unit_name("bob")
    assert unit_for_label("custom.service") == "custom.service"


def test_systemd_unit_text(tmp_path):
    home = tmp_path / "Jarvis root/instances/bob"
    svc = SystemdService(name="bob", home=home, repo=tmp_path / "repo", unit_dir=tmp_path / "units")
    unit = svc.build_unit("/opt/uv/bin/uv")
    assert f"WorkingDirectory={home}" in unit
    assert f'Environment="JARVIS_HOME={home}"' in unit
    assert 'Environment="PATH=/opt/uv/bin' in unit and 'Environment="PYTHONUNBUFFERED=1"' in unit
    exec_line = next(line for line in unit.splitlines() if line.startswith("ExecStart="))
    assert exec_line.startswith(f'ExecStart="{tmp_path / "repo/.venv/bin/python"}" -c "')
    assert exec_line.index("bootguard.run()") < exec_line.index("main import run")
    assert "Restart=on-failure" in unit and "WantedBy=default.target" in unit
    assert f"StandardOutput=append:{svc.log}" in unit and svc.log.name.endswith("-bob.log")
    classic = SystemdService(repo=tmp_path / "repo", unit_dir=tmp_path / "units")
    assert classic.label == "personal-claude-assistant.service"
    assert "JARVIS_HOME" not in classic.build_unit("/opt/uv/bin/uv")


def test_systemd_unit_keeps_dollar_and_percent_in_an_instance_folder(tmp_path):
    """``Environment=`` does not expand ``$`` (doubling it would change the value); ``%`` is a specifier
    everywhere, also in the unquoted path settings."""
    home = tmp_path / "my $HOME 50%"
    unit = SystemdService("bob", home, repo=tmp_path / "repo", unit_dir=tmp_path / "units").build_unit(
        "/u/uv"
    )
    assert f'Environment="JARVIS_HOME={tmp_path}/my $HOME 50%%"' in unit
    assert f"WorkingDirectory={tmp_path}/my $HOME 50%%" in unit
    assert quote("a$b", dollar=False) == '"a$b"' and quote("a$b") == '"a$$b"'


def test_systemd_quote_disables_expansion():
    assert quote('a "b" 100% $HOME') == '"a \\"b\\" 100%% $$HOME"'
    assert quote("K=100% $x", dollar=False) == '"K=100%% $x"'  # Environment=: no $ expansion to switch off


def test_systemd_unit_escapes_percent_and_keeps_dollar_in_paths(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "personal_claude_assistant.instances.systemd.log_file", lambda n: tmp_path / "50%" / "l.log"
    )
    home = tmp_path / "my$data 100%"
    unit = SystemdService(name="bob", home=home, repo=tmp_path / "repo").build_unit("/opt/uv/bin/uv")
    assert f"WorkingDirectory={tmp_path}/my$data 100%%\n" in unit
    assert f'Environment="JARVIS_HOME={tmp_path}/my$data 100%%"' in unit
    assert f"StandardOutput=append:{tmp_path}/50%%/l.log\n" in unit
    assert f"StandardError=append:{tmp_path}/50%%/l.log\n" in unit


def test_systemd_install_start_stop_uninstall(tmp_path, monkeypatch):
    monkeypatch.setattr("personal_claude_assistant.instances.systemd.log_file", lambda n: tmp_path / "l.log")
    sc = FakeSystemctl()
    repo = _repo(tmp_path)
    svc = SystemdService(name="bob", home=tmp_path, repo=repo, systemctl=sc, unit_dir=tmp_path / "units")
    assert svc.status() == {} and not svc.installed()
    assert svc.start().startswith("not installed")
    assert svc.install("/usr/bin/uv") == ""
    assert svc.unit_path.read_text().startswith("[Unit]")
    assert [c[0] for c in sc.calls if c[0] != "show"] == ["daemon-reload", "enable", "restart"]
    assert svc.loaded() and svc.status() == {
        "state": "active",
        "pid": "4242",
        "last exit code": "0",
        "runs": "1",
    }
    svc.stop()
    assert not svc.loaded() and svc.installed() and svc.status()["state"] == "inactive"
    assert svc.start() == "" and svc.restart() == "" and svc.loaded()
    svc.uninstall()
    assert not svc.unit_path.exists() and sc.calls[-1] == ("daemon-reload",)


def test_systemd_install_errors(tmp_path, monkeypatch):
    monkeypatch.setattr("personal_claude_assistant.instances.systemd.log_file", lambda n: tmp_path / "l.log")
    sc = FakeSystemctl()
    svc = SystemdService(repo=tmp_path / "none", systemctl=sc, unit_dir=tmp_path / "units")
    assert svc.install("/usr/bin/uv") == "run `uv sync` first"
    sc.fail = "enable"
    svc = SystemdService(repo=_repo(tmp_path), systemctl=sc, unit_dir=tmp_path / "units")
    assert svc.install("/usr/bin/uv") == "systemctl enable failed: boom"


def test_cli_uses_systemd_on_linux(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr("personal_claude_assistant.instances.systemd.log_file", lambda n: tmp_path / "l.log")
    sc = FakeSystemctl()
    kw = {"platform": "linux", "systemctl": sc, "unit_dir": tmp_path / "units", "repo": _repo(tmp_path)}
    monkeypatch.setattr(cli, "SERVICE_KW", kw)
    monkeypatch.setattr("shutil.which", lambda t: "/usr/bin/" + t if t == "uv" else None)
    root = tmp_path / "root"
    assert cli.main(["--root", str(root), "new", "alice"]) == 0
    out = capsys.readouterr().out
    assert "systemd personal-claude-assistant-alice.service installed" in out and "enable-linger" in out
    assert (tmp_path / "units/personal-claude-assistant-alice.service").is_file()
    assert cli.main(["--root", str(root), "restart", "alice", "--force"]) == 0
    assert sc.calls[-1] == ("restart", "personal-claude-assistant-alice.service")
    assert cli.main(["--root", str(root), "stop", "alice"]) == 0
    assert cli.main(["--root", str(root), "list"]) == 0
    assert "inactive" in capsys.readouterr().out


def test_cli_without_service_manager(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(cli, "SERVICE_KW", {"platform": "freebsd14"})
    root = tmp_path / "root"
    assert cli.main(["--root", str(root), "new", "alice"]) == 0  # the folder is still created
    assert "service not installed" in capsys.readouterr().err
    assert (root / "instances/alice/config.yaml").is_file()
    assert cli.main(["--root", str(root), "start", "alice"]) == 1


# --- Task Scheduler (Windows) -------------------------------------------------------------------

TASK_NS = "{http://schemas.microsoft.com/windows/2004/02/mit/task}"
TASK_MOD = "personal_claude_assistant.instances.taskscheduler"


class FakeTasks:
    """Stands in for ``schtasks`` and the PowerShell state query; records every command line."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, ...]] = []
        self.known: set[str] = set()
        self.running: set[str] = set()
        self.fail: str | None = None
        self.lingers = 0
        """How many state queries after ``/End`` still say "Running"."""

    def __call__(self, *argv: str) -> subprocess.CompletedProcess[str]:
        self.calls.append(argv)
        if argv[0] == "powershell":
            task = argv[-1].split("-TaskName '", 1)[1].split("'", 1)[0]
            if task not in self.known:
                return subprocess.CompletedProcess(argv, 1, "", "no such task")
            running = task in self.running or self.lingers > 0
            self.lingers = max(0, self.lingers - 1)
            out = f"state={'Running' if running else 'Ready'}\r\nlast exit code=0\r\n"
            return subprocess.CompletedProcess(argv, 0, out, "")
        assert argv[0] == "schtasks" and argv[2] == "/TN"
        verb, task = argv[1], argv[3]
        if verb == self.fail:
            return subprocess.CompletedProcess(argv, 1, "", "boom")
        if verb == "/Create":
            self.known.add(task)
        elif verb == "/Run":
            self.running.add(task)
        elif verb == "/End":
            self.running.discard(task)
        elif verb == "/Delete":
            self.known.discard(task)
        return subprocess.CompletedProcess(argv, 0, "", "")

    def verbs(self) -> list[str]:
        return [c[1] for c in self.calls if c[0] == "schtasks"]


def _win_repo(tmp_path: Path, windowless: bool = True) -> Path:
    repo = tmp_path / "repo"
    (repo / ".venv/Scripts").mkdir(parents=True, exist_ok=True)
    for exe in ("python.exe", "pythonw.exe") if windowless else ("python.exe",):
        (repo / ".venv/Scripts" / exe).write_text("")
    return repo


def _task(tmp_path: Path, monkeypatch, **kw) -> tuple[TaskSchedulerService, FakeTasks]:
    monkeypatch.setattr(f"{TASK_MOD}.log_file", lambda n: tmp_path / "logs" / "l.log")
    monkeypatch.setattr(f"{TASK_MOD}.shutil.which", lambda t: "C:/Windows/System32/" + t)
    tasks = FakeTasks()
    kw.setdefault("repo", _win_repo(tmp_path))
    args = {"run": tasks, "task_dir": tmp_path / "tasks", "user": "BOX\\me", "sleep": lambda s: None}
    return TaskSchedulerService(**(args | kw)), tasks


def test_task_names_and_literal():
    assert task_name(None) == "personal-claude-assistant"
    assert task_name("bob") == "personal-claude-assistant-bob"
    path = 'C:\\Users\\o\'neil\\Jarvis "x"'
    lit = py_literal(path)
    assert '"' not in lit and eval(lit) == path


def test_task_xml(tmp_path, monkeypatch):
    import xml.etree.ElementTree as ET

    home = tmp_path / "Jarvis root/instances/bob"
    svc, _ = _task(tmp_path, monkeypatch, name="bob", home=home)
    xml = svc.build_xml()
    assert xml.startswith('<?xml version="1.0" encoding="UTF-16"?>')
    root = ET.fromstring(xml.split("?>", 1)[1])

    def text(path: str) -> str | None:
        return root.findtext("/".join(TASK_NS + p for p in path.split("/")))

    assert root.tag == TASK_NS + "Task" and text("RegistrationInfo/Description").endswith("(bob)")
    assert text("Triggers/LogonTrigger/UserId") == "BOX\\me" == text("Principals/Principal/UserId")
    assert text("Principals/Principal/LogonType") == "InteractiveToken"
    assert text("Settings/ExecutionTimeLimit") == "PT0S" and text("Settings/RestartOnFailure/Count") == "999"
    assert text("Settings/DisallowStartIfOnBatteries") == "false"
    assert text("Actions/Exec/Command").endswith("pythonw.exe")
    assert text("Actions/Exec/WorkingDirectory") == str(home)
    args = text("Actions/Exec/Arguments")
    code = args[4:-1]
    assert args.startswith('-c "') and args.endswith('"') and '"' not in code
    assert f"os.environ['JARVIS_HOME'] = '{home}'" in code and f"os.chdir('{home}')" in code
    assert code.index("sys.stderr = open(") < code.index("bootguard.run()") < code.index("main import run")
    compile(code, "<task>", "exec")

    plain = _win_repo(tmp_path / "plain", windowless=False)
    classic, _ = _task(tmp_path, monkeypatch, repo=plain, user="")
    xml = classic.build_xml()
    assert classic.label == "personal-claude-assistant" and "JARVIS_HOME" not in xml and "UserId" not in xml
    assert "python.exe</Command>" in xml and "pythonw" not in xml


def test_task_install_start_stop_uninstall(tmp_path, monkeypatch):
    svc, tasks = _task(tmp_path, monkeypatch, name="bob", home=tmp_path)
    assert svc.status() == {} and not svc.installed() and not svc.loaded()
    assert svc.start().startswith("not installed")
    assert svc.install() == ""
    assert svc.task_path.read_bytes()[:2] in (b"\xff\xfe", b"\xfe\xff")  # UTF-16 with a byte-order mark
    assert svc.task_path.read_text(encoding="utf-16").startswith("<?xml")
    assert tasks.verbs() == ["/End", "/Create", "/Run"]
    create = next(c for c in tasks.calls if c[1] == "/Create")
    assert create[2:] == ("/TN", "personal-claude-assistant-bob", "/XML", str(svc.task_path), "/F")
    assert svc.loaded() and svc.status() == {"state": "running", "last exit code": "0"}
    svc.stop()
    assert not svc.loaded() and svc.installed() and svc.status()["state"] == "ready"
    assert svc.start() == "" and svc.loaded()
    assert svc.restart() == "" and svc.loaded() and tasks.verbs()[-2:] == ["/End", "/Run"]
    svc.uninstall()
    assert not svc.task_path.exists() and tasks.verbs()[-2:] == ["/End", "/Delete"] and svc.status() == {}


def test_task_restart_waits_until_the_old_run_ended(tmp_path, monkeypatch):
    naps: list[float] = []
    svc, tasks = _task(tmp_path, monkeypatch, sleep=naps.append)
    assert svc.install() == "" and naps == []
    tasks.lingers = 2  # the scheduler reports "Running" for two more polls after /End
    assert svc.restart() == "" and naps == [0.5, 0.5] and tasks.verbs()[-2:] == ["/End", "/Run"]


def test_task_install_errors(tmp_path, monkeypatch):
    svc, tasks = _task(tmp_path, monkeypatch, repo=tmp_path / "none")
    assert svc.install() == "run `uv sync` first"
    svc, tasks = _task(tmp_path, monkeypatch)
    tasks.fail = "/Create"
    assert svc.install() == "schtasks /Create failed: boom"
    monkeypatch.setattr(f"{TASK_MOD}.shutil.which", lambda t: None)
    assert svc.install().startswith("schtasks not found")


def test_cli_uses_task_scheduler_on_windows(tmp_path, monkeypatch, capsys):
    svc, tasks = _task(tmp_path, monkeypatch)
    kw = {"platform": "win32", "run": tasks, "task_dir": tmp_path / "tasks", "repo": svc.repo, "user": ""}
    monkeypatch.setattr(cli, "SERVICE_KW", kw)
    root = tmp_path / "root"
    assert cli.main(["--root", str(root), "new", "alice"]) == 0
    out = capsys.readouterr().out
    assert "taskscheduler personal-claude-assistant-alice installed" in out and "log on" in out
    assert (tmp_path / "tasks/personal-claude-assistant-alice.xml").is_file()
    assert cli.main(["--root", str(root), "restart", "alice", "--force"]) == 0
    assert tasks.verbs()[-2:] == ["/End", "/Run"]
    assert cli.main(["--root", str(root), "stop", "alice"]) == 0
    assert cli.main(["--root", str(root), "list"]) == 0
    assert "ready" in capsys.readouterr().out


def test_restart_command_per_os():
    mac = restart_command("com.personal-claude-assistant.bob", "darwin")
    assert mac[:3] == ["launchctl", "kickstart", "-k"] and mac[3].endswith(
        "/com.personal-claude-assistant.bob"
    )
    assert restart_command("com.personal-claude-assistant.bob", "linux") == [
        "systemctl",
        "--user",
        "restart",
        "personal-claude-assistant-bob.service",
    ]
    with pytest.raises(RuntimeError, match="by hand"):
        restart_command("x", "win32")


def test_instance_for_label():
    assert instance_for_label("com.personal-claude-assistant.bot") is None
    assert instance_for_label("com.personal-claude-assistant.bob") == "bob"
    assert instance_for_label(task_name(None)) is None and instance_for_label(task_name("bob")) == "bob"
    for foreign in ("x", "com.example.bot", "com.personal-claude-assistant.", "personal-claude-assistant-"):
        with pytest.raises(ValueError, match="not a service"):
            instance_for_label(foreign)


async def test_debugger_restart_on_windows_starts_a_detached_helper(tmp_path):
    calls = []
    await launchd_restart(
        "com.personal-claude-assistant.bob", "win32", lambda *a, **kw: calls.append((a, kw))
    )
    ((argv,), kw) = calls[0]
    assert argv[0] == sys.executable and argv[1] == "-c" and argv[3] == "bob"
    assert kw["creationflags"] & 0x01000000  # out of the task's job, else /End would stop the helper too
    assert kw["stdout"] == kw["stderr"] == kw["stdin"] == subprocess.DEVNULL
    await launchd_restart("com.personal-claude-assistant.bot", "win32", lambda *a, **kw: calls.append(a))
    assert calls[1][0][3] == ""  # the classic single task

    # what the helper runs: end the task, wait until the scheduler saw it stop, run it again
    ran, state = [], {"running": True}

    def run(*argv):
        ran.append(argv[:2])
        if argv[:2] == ("schtasks", "/End"):
            state["running"] = False
        out = "state=Running\n" if state["running"] else "state=Ready\n"
        return subprocess.CompletedProcess(argv, 0, out, "")

    seen = {}

    class Task(TaskSchedulerService):
        def __init__(self, name=None):
            super().__init__(name=name, run=run, task_dir=tmp_path, sleep=lambda s: None)
            (tmp_path / f"{self.label}.xml").write_text("<Task/>", encoding="utf-8")
            seen["label"] = self.label

    scope = {"__name__": "helper"}
    fake_sys = SimpleNamespace(argv=["-c", "bob"], exit=lambda code: seen.setdefault("exit", code))
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr("personal_claude_assistant.instances.taskscheduler.TaskSchedulerService", Task)
        mp.setitem(sys.modules, "sys", fake_sys)
        exec(WINDOWS_RESTART, scope)
    assert seen == {"label": "personal-claude-assistant-bob", "exit": 0}
    assert [c[1] for c in ran if c[0] == "schtasks"] == ["/End", "/Run"]


async def test_debugger_restart_on_windows_reports_what_it_cannot_do():
    def no_breakaway(*a, **kw):
        raise OSError("access denied")

    with pytest.raises(RuntimeError, match="helper failed to start"):
        await launchd_restart("com.personal-claude-assistant.bob", "win32", no_breakaway)
    with pytest.raises(RuntimeError, match="by hand"):
        await launchd_restart("some-other-task", "win32", lambda *a, **kw: None)


# --- speech-to-text backend ---------------------------------------------------------------------


def test_backend_choice():
    assert transcribe.pick_backend("auto", apple_silicon=True) == "mlx"
    assert transcribe.pick_backend("auto", apple_silicon=False) == "faster-whisper"
    assert transcribe.pick_backend("faster-whisper", apple_silicon=True) == "faster-whisper"
    assert transcribe.pick_backend("mlx", apple_silicon=False) == "mlx"
    assert isinstance(transcribe.make_transcriber(MediaConfig(), True), transcribe.WhisperTranscriber)
    other = transcribe.make_transcriber(MediaConfig(faster_whisper_model="base"), False)
    assert isinstance(other, transcribe.FasterWhisperTranscriber)
    assert (other.model, other.compute_type) == ("base", "int8")


class FakeWhisperModel:
    def __init__(self, duration: float, fail: bool = False) -> None:
        self.duration, self.fail = duration, fail

    def transcribe(self, path: str):
        if self.fail:
            raise ValueError("bad audio")
        segs = (SimpleNamespace(text=t) for t in (" Hello", " world. "))
        return segs, SimpleNamespace(duration=self.duration)


async def test_faster_whisper_transcribes_and_caps(tmp_path):
    t = transcribe.FasterWhisperTranscriber("small", 1)
    t._loaded = FakeWhisperModel(12.0)
    assert await t.transcribe(tmp_path / "v.ogg") == "Hello world."
    t._loaded = FakeWhisperModel(61.0)
    with pytest.raises(transcribe.TranscriptionError, match="longer than 1 minutes"):
        await t.transcribe(tmp_path / "v.ogg")
    t._loaded = FakeWhisperModel(1.0, fail=True)
    with pytest.raises(transcribe.TranscriptionError, match="decode"):
        await t.transcribe(tmp_path / "v.ogg")


async def test_faster_whisper_missing_package_gives_hint(tmp_path, monkeypatch):
    monkeypatch.setitem(sys.modules, "faster_whisper", None)  # import raises ImportError
    with pytest.raises(transcribe.TranscriptionError, match="--extra voice"):
        await transcribe.FasterWhisperTranscriber("small", 1).transcribe(tmp_path / "v.ogg")


# --- keyring fallback ---------------------------------------------------------------------------


def test_keychain_item_uses_keyring_off_macos():
    cfg = MailListenerConfig(password_keychain=KeychainItem(service="svc", account="acc"))
    seen: list[tuple[str, str]] = []

    def get(service: str, account: str) -> str:
        seen.append((service, account))
        return "pw"

    def no_security(*a, **kw):
        raise AssertionError("security must not run off macOS")

    assert resolve_password(cfg, no_security, platform="linux", keyring_get=get) == "pw"
    assert seen == [("svc", "acc")]


def test_keyring_errors_are_password_errors(monkeypatch):
    cfg = MailListenerConfig(password_keychain=KeychainItem(service="svc", account="acc"))
    monkeypatch.setitem(sys.modules, "keyring", None)
    with pytest.raises(PasswordError, match="--extra secrets"):
        resolve_password(cfg, platform="linux")

    def boom(service: str, account: str) -> str:
        raise RuntimeError("s3cret backend text")

    fake = SimpleNamespace(get_password=boom)
    monkeypatch.setitem(sys.modules, "keyring", fake)
    with pytest.raises(PasswordError) as e:
        resolve_password(cfg, platform="win32")
    assert "s3cret" not in str(e.value) and e.value.__cause__ is None
    fake.get_password = lambda s, a: None
    with pytest.raises(PasswordError, match="not found"):
        resolve_password(cfg, platform="linux")
    fake.get_password = lambda s, a: "pw"
    assert resolve_password(cfg, platform="linux") == "pw"


# --- stop signals -------------------------------------------------------------------------------


async def test_stop_signals_fall_back_without_loop_support():
    class WindowsLoop:
        def add_signal_handler(self, sig, cb):
            raise NotImplementedError

        def call_soon_threadsafe(self, cb):
            cb()

    stop = asyncio.Event()
    handlers = {}
    install_stop_signals(WindowsLoop(), stop, signal_fn=lambda sig, h: handlers.setdefault(sig, h))
    assert set(handlers) == {signal.SIGINT, signal.SIGTERM} and not stop.is_set()
    handlers[signal.SIGTERM](signal.SIGTERM, None)
    assert stop.is_set()


async def test_stop_signals_use_the_loop_when_possible():
    seen = []
    loop = SimpleNamespace(add_signal_handler=lambda sig, cb: seen.append(sig))
    install_stop_signals(loop, asyncio.Event(), signal_fn=lambda *a: seen.append("fallback"))
    assert seen == [signal.SIGINT, signal.SIGTERM]


# --- doctor: Platform ---------------------------------------------------------------------------


def _settings(tmp_path, **kw) -> Settings:
    return Settings(data_dir=tmp_path, **kw)


def _report(settings, **kw):
    base = {"which": lambda t: f"/usr/bin/{t}", "has_module": lambda m: True, "exists": lambda p: True}
    return platform_report(settings, **{"container": False, **base, **kw})


def test_platform_macos_is_quiet(tmp_path):
    where, inactive, problems = _report(_settings(tmp_path), platform="darwin", apple_silicon=True)
    assert (where, inactive, problems) == ("macos", [], [])


def test_platform_lists_macos_only_features_on_linux(tmp_path):
    s = _settings(
        tmp_path,
        spotify={"enabled": True, "speakers": [{"name": "Box", "address": "aa-bb-cc-dd-ee-ff"}]},
        library={"finder_link": "~/Jarvis Library"},
        debugger={"enabled": True},
        connectivity={"enabled": True},
    )
    where, inactive, problems = _report(
        s, platform="linux", apple_silicon=False, container=True, which=lambda t: None, exists=lambda p: False
    )
    assert where == "linux (container)" and problems == []
    text = " | ".join(inactive)
    for part in ("Bluetooth speakers", "Finder", "debugger", "Tailscale watchdog (CLI not found)"):
        assert part in text


def test_platform_names_the_missing_pdf_renderer_off_macos(tmp_path):
    note = "library thumbnails of text PDFs (no pdftoppm: install poppler-utils)"
    s = _settings(tmp_path)
    for name in ("linux", "win32"):
        assert note in _report(s, platform=name, apple_silicon=False, which=lambda t: None)[1]
        assert note not in _report(s, platform=name, apple_silicon=False)[1]  # pdftoppm installed
    assert note not in _report(s, platform="darwin", apple_silicon=True, which=lambda t: None)[1]  # QuickLook
    off = _settings(tmp_path, library={"enabled": False})
    assert note not in _report(off, platform="linux", apple_silicon=False, which=lambda t: None)[1]


def test_platform_problems_for_enabled_features(tmp_path):
    s = _settings(
        tmp_path,
        mail_listener={
            "enabled": True,
            "host": "imap.example",
            "user": "u@example",
            "password_keychain": {"service": "svc", "account": "acc"},
            "imap_via": "system_python",
        },
    )
    _w, _i, problems = _report(
        s, platform="linux", apple_silicon=False, which=lambda t: None, has_module=lambda m: False
    )
    text = " | ".join(problems)
    assert "--extra secrets" in text and "system_python" in text and "--extra voice" in text
    _w, _i, mac = _report(_settings(tmp_path), platform="darwin", apple_silicon=True, which=lambda t: None)
    assert mac == ["voice memos: ffmpeg is not installed"]
    forced = _settings(tmp_path, media={"stt_backend": "mlx"})
    assert "Apple Silicon" in _report(forced, platform="linux", apple_silicon=False)[2][0]


def test_platform_bluetooth_speakers_per_os(tmp_path):
    s = _settings(
        tmp_path, spotify={"enabled": True, "speakers": [{"name": "Box", "address": "aa-bb-cc-dd-ee-ff"}]}
    )
    assert _report(s, platform="linux", apple_silicon=False) == ("linux", [], [])  # bluetoothctl present
    _w, inactive, problems = _report(s, platform="linux", apple_silicon=False, which=lambda t: None)
    assert not any("Bluetooth" in i for i in inactive) and any("bluetoothctl" in p for p in problems)
    _w, inactive, problems = _report(s, platform="win32", apple_silicon=False)
    assert "Bluetooth speakers (macOS/Linux only)" in inactive and problems == []


def test_platform_debugger_restart_is_listed_without_a_service_manager(tmp_path):
    s = _settings(tmp_path, debugger={"enabled": True})
    _w, inactive, problems = _report(s, platform="freebsd14", apple_silicon=False)
    assert any("debugger restart" in i and "by hand" in i for i in inactive) and problems == []
    for platform in ("darwin", "linux", "win32"):
        assert not any("debugger" in i for i in _report(s, platform=platform, apple_silicon=False)[1])
    assert not any("debugger" in i for i in _report(_settings(tmp_path), platform="freebsd14")[1])  # off


async def test_check_platform(tmp_path):
    kw = {"container": False, "which": lambda t: "/x", "has_module": lambda m: True, "exists": lambda p: True}
    ok = await check_platform(_settings(tmp_path), platform="linux", apple_silicon=False, **kw)
    assert ok.ok and ok.name == "Platform" and ok.detail.startswith("linux")
    bad = await check_platform(
        _settings(tmp_path), platform="linux", apple_silicon=False, **{**kw, "has_module": lambda m: False}
    )
    assert not bad.ok and "faster-whisper" in bad.detail and "platforms.md" in bad.fix_hint


def test_platform_reports_a_machine_clock_in_another_zone_than_configured(tmp_path):
    winter = datetime(2030, 1, 15, 12, tzinfo=UTC)
    summer = datetime(2030, 7, 15, 12, tzinfo=UTC)
    berlin = _settings(tmp_path, routines={"timezone": "Europe/Berlin"})
    kw = {"platform": "linux", "apple_silicon": False}

    problems = _report(berlin, now=winter, machine_tz=UTC, **kw)[2]
    assert len(problems) == 1
    assert "UTC+00:00" in problems[0] and "Europe/Berlin (UTC+01:00)" in problems[0]
    assert "timedatectl set-timezone Europe/Berlin" in problems[0]
    assert "UTC+02:00" in _report(berlin, now=summer, machine_tz=UTC, **kw)[2][0]

    assert _report(berlin, now=winter, machine_tz=ZoneInfo("Europe/Berlin"), **kw)[2] == []
    assert _report(berlin, now=summer, machine_tz=ZoneInfo("Europe/Paris"), **kw)[2] == []  # same offset
    assert _report(berlin, now=winter, machine_tz=timezone(timedelta(hours=1)), **kw)[2] == []
    # no zone configured: the machine's time is the setting, nothing to compare
    assert _report(_settings(tmp_path), now=winter, machine_tz=UTC, **kw)[2] == []
    assert clock_mismatch("Not/AZone", winter, UTC) is None  # a wrong name is the config check's job
    west = clock_mismatch("Europe/Berlin", winter, timezone(timedelta(hours=-3, minutes=-30)))
    assert west is not None and "UTC-03:30" in west


def test_platform_qwen3_voice(tmp_path):
    s = _settings(tmp_path, tts={"enabled": True, "engine": "qwen3"})
    _w, inactive, problems = _report(s, platform="linux", apple_silicon=False)
    assert problems == [] and any("Qwen3 voice (Apple Silicon only" in i for i in inactive)
    _w, inactive, _p = _report(
        s, platform="darwin", apple_silicon=True, has_module=lambda m: m != "mlx_audio"
    )
    assert any("--extra voice-mlx" in i for i in inactive)
    assert _report(s, platform="darwin", apple_silicon=True)[1] == []
    piper = _settings(tmp_path, tts={"enabled": True, "engine": "piper"})
    assert _report(piper, platform="linux", apple_silicon=False)[1] == []


# --- jarvis-claude ------------------------------------------------------------------------------


def test_jarvis_claude_execs_the_sdk_cli(monkeypatch):
    from personal_claude_assistant.doctor import checks
    from personal_claude_assistant.util import claude_cli

    seen = []
    monkeypatch.setattr(checks, "find_claude_cli", lambda: "/opt/claude")
    monkeypatch.setattr(claude_cli.sys, "platform", "linux")
    monkeypatch.setattr(claude_cli.os, "execv", lambda path, argv: seen.append((path, argv)))
    claude_cli.main(["auth", "status"])
    assert seen == [("/opt/claude", ["/opt/claude", "auth", "status"])]
    monkeypatch.setattr(checks, "find_claude_cli", lambda: None)
    with pytest.raises(SystemExit, match="uv sync"):
        claude_cli.main([])


def test_jarvis_claude_on_windows_runs_the_cli_and_passes_its_exit_code_on(monkeypatch):
    from personal_claude_assistant.doctor import checks
    from personal_claude_assistant.util import claude_cli

    seen = []
    monkeypatch.setattr(checks, "find_claude_cli", lambda: r"C:\sdk\claude.exe")
    monkeypatch.setattr(claude_cli.sys, "platform", "win32")
    monkeypatch.setattr(claude_cli.os, "execv", lambda *a: pytest.fail("no real exec on Windows"))
    monkeypatch.setattr(claude_cli.subprocess, "call", lambda argv: seen.append(argv) or 3)
    with pytest.raises(SystemExit) as stop:
        claude_cli.main(["auth", "status"])
    assert stop.value.code == 3 and seen == [[r"C:\sdk\claude.exe", "auth", "status"]]


def test_platform_security_permission_checks_are_listed_on_windows(tmp_path):
    s = _settings(tmp_path)  # the security check is on by default
    _w, inactive, problems = _report(s, platform="win32", apple_silicon=False)
    assert any("file permission checks" in i for i in inactive) and problems == []
    assert not any("permission" in i for i in _report(s, platform="linux", apple_silicon=False)[1])
    off = _settings(tmp_path, security={"enabled": False})
    assert not any("permission" in i for i in _report(off, platform="win32", apple_silicon=False)[1])


# --- subprocess output decoding (must not depend on the locale) -----------------------------------------

ODD_BYTES = (
    "import sys; sys.stdout.buffer.write(b'ok \\xe2\\x80\\x9d \\x81\\xff'); sys.stderr.buffer.write(b'\\x81')"
)


def test_debugger_run_decodes_utf8_and_survives_stray_bytes(tmp_path):
    from personal_claude_assistant.debugger import git

    r = git.run([sys.executable, "-c", ODD_BYTES], tmp_path)
    assert r.ok and r.out.startswith("ok ” ") and "�" in r.out and r.err == "�"


def test_task_scheduler_runner_survives_console_code_page_bytes():
    from personal_claude_assistant.instances import taskscheduler

    r = taskscheduler._run(sys.executable, "-c", ODD_BYTES)
    assert r.returncode == 0 and r.stdout.startswith("ok ") and r.stderr


def test_bootguard_revert_reads_git_output_as_utf8(tmp_path, monkeypatch):
    from personal_claude_assistant import bootguard

    seen: list[dict] = []

    def fake_run(argv, **kw):
        seen.append(kw)
        return subprocess.CompletedProcess(argv, 0, "", "")

    monkeypatch.setattr(bootguard.subprocess, "run", fake_run)
    assert bootguard.revert(tmp_path, "abc123") == (True, "")
    assert seen and all(kw["encoding"] == "utf-8" and kw["errors"] == "replace" for kw in seen)


def test_platform_checks_offsite_backup_tools(tmp_path):
    item = KeychainItem(service="s", account="a")
    s = _settings(tmp_path, backup=dict(offsite=dict(recipient_keychain=item, disk_path=str(tmp_path))))
    assert _report(s, platform="linux", apple_silicon=False)[2] == []
    no_age = _report(s, platform="darwin", apple_silicon=True, which=lambda t: None, exists=lambda p: True)
    assert [p for p in no_age[2] if "age tool" in p]
    no_ring = _report(s, platform="linux", apple_silicon=False, has_module=lambda m: m != "keyring")
    assert [p for p in no_ring[2] if "keyring" in p and "off-machine" in p]
    assert not [p for p in _report(s, platform="darwin", has_module=lambda m: False)[2] if "keyring" in p]
    plain = _settings(tmp_path, backup=dict(offsite=dict(recipient="age1x", disk_path=str(tmp_path))))
    assert not [p for p in _report(plain, platform="linux", has_module=lambda m: False)[2] if "backup" in p]
    off = _settings(tmp_path, backup=dict(enabled=False, offsite=dict(recipient="age1x")))
    assert not [p for p in _report(off, platform="linux", which=lambda t: None)[2] if "backup" in p]
    assert not [
        p for p in _report(_settings(tmp_path), platform="linux", which=lambda t: None)[2] if "age" in p
    ]


# --- console output that a narrow code page cannot encode --------------------------------------------


def _stream(encoding: str):
    import io

    raw = io.BytesIO()
    return raw, io.TextIOWrapper(raw, encoding=encoding, write_through=True)


def test_tolerant_stdout_escapes_what_a_windows_pipe_cannot_encode(monkeypatch):
    from personal_claude_assistant.util.console import tolerant_stdout

    raw, out = _stream("cp1252")
    with pytest.raises(UnicodeEncodeError):
        print("✓ up", file=out)
    tolerant_stdout(out)
    print("✓ grün →", file=out)
    assert raw.getvalue() == b"\\u2713 gr\xfcn \\u2192\n"  # the encoding stays, nothing is lost
    raw, utf = _stream("UTF-8")
    tolerant_stdout(utf)
    assert utf.errors == "strict"
    print("✓", file=utf)
    assert raw.getvalue() == "✓\n".encode()
    monkeypatch.setattr(sys, "stdout", None)  # pythonw.exe
    tolerant_stdout()
    closed = _stream("cp1252")[1]
    closed.close()
    tolerant_stdout(closed)
    tolerant_stdout(SimpleNamespace(encoding="cp1252"))  # a stand-in stream without reconfigure


def test_instances_cli_prints_through_a_narrow_code_page(tmp_path, monkeypatch):
    raw, out = _stream("cp1252")
    monkeypatch.setattr(sys, "stdout", out)
    assert cli.main(["--root", str(tmp_path), "list"]) == 0
    assert out.errors == "backslashreplace" and b"no instances" in raw.getvalue()


def test_platform_finds_local_bin_tailscale(tmp_path):
    s = _settings(tmp_path, connectivity={"enabled": True})
    kw = {"platform": "linux", "apple_silicon": False, "which": lambda t: None}
    assert any("Tailscale" in i for i in _report(s, exists=lambda p: False, **kw)[1])
    assert not any("Tailscale" in i for i in _report(s, exists=lambda p: p.name == "tailscale", **kw)[1])
