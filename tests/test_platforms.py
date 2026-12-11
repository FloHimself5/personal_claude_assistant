"""Platform switches: OS info, file locks, service managers (launchd/systemd/none), speech-to-text backend,
keyring fallback, stop signals and the doctor's Platform check. Fakes only."""

from __future__ import annotations

import asyncio
import os
import signal
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from personal_claude_assistant.config import KeychainItem, MailListenerConfig, MediaConfig, Settings
from personal_claude_assistant.debugger.service import restart_command
from personal_claude_assistant.doctor.platform import check_platform, platform_report
from personal_claude_assistant.instances import cli
from personal_claude_assistant.instances.home import log_file, unit_for_label, unit_name
from personal_claude_assistant.instances.launchd import Service
from personal_claude_assistant.instances.service import WINDOWS_HINT, NoService, make_service, service_kind
from personal_claude_assistant.instances.systemd import SystemdService, quote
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
    held: set[str] = set()

    def locking(fd: int, mode: int, nbytes: int) -> None:
        calls.append((mode, nbytes))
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
    assert [service_kind(p) for p in ("darwin", "linux", "win32")] == ["launchd", "systemd", None]
    assert isinstance(make_service("bob", tmp_path, platform="darwin"), Service)
    assert isinstance(make_service("bob", tmp_path, platform="linux"), SystemdService)
    none = make_service("bob", tmp_path, platform="win32")
    assert isinstance(none, NoService) and none.install() == WINDOWS_HINT and none.start() == WINDOWS_HINT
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


def test_systemd_quote_disables_expansion():
    assert quote('a "b" 100% $HOME') == '"a \\"b\\" 100%% $$HOME"'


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
    monkeypatch.setattr(cli, "SERVICE_KW", {"platform": "win32"})
    root = tmp_path / "root"
    assert cli.main(["--root", str(root), "new", "alice"]) == 0  # the folder is still created
    assert "service not installed" in capsys.readouterr().err
    assert (root / "instances/alice/config.yaml").is_file()
    assert cli.main(["--root", str(root), "start", "alice"]) == 1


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
    assert inactive == [] and any("bluetoothctl" in p for p in problems)
    _w, inactive, problems = _report(s, platform="win32", apple_silicon=False)
    assert "Bluetooth speakers (macOS/Linux only)" in inactive and problems == []


async def test_check_platform(tmp_path):
    kw = {"container": False, "which": lambda t: "/x", "has_module": lambda m: True, "exists": lambda p: True}
    ok = await check_platform(_settings(tmp_path), platform="linux", apple_silicon=False, **kw)
    assert ok.ok and ok.name == "Platform" and ok.detail == "linux"
    bad = await check_platform(
        _settings(tmp_path), platform="linux", apple_silicon=False, **{**kw, "has_module": lambda m: False}
    )
    assert not bad.ok and "faster-whisper" in bad.detail and "platforms.md" in bad.fix_hint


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
