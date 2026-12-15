"""systemd extras: watchdog/notify, unit lines, enable/disable, linger notes, backend pick."""

from __future__ import annotations

import asyncio
import socket
import subprocess

from personal_claude_assistant.doctor.platform import linux_service_notes
from personal_claude_assistant.instances.service import make_service
from personal_claude_assistant.instances.systemd import SystemdService, linger_enabled
from personal_claude_assistant.util import sdnotify


def test_unit_has_notify_watchdog_and_journal_identifier(tmp_path):
    unit = SystemdService("bob", tmp_path, repo=tmp_path / "r", unit_dir=tmp_path).build_unit("/u/uv")
    for line in ("Type=notify", "NotifyAccess=main", "WatchdogSec=120", "Restart=on-failure"):
        assert line in unit.splitlines()
    assert "SyslogIdentifier=personal-claude-assistant-bob" in unit


def test_enable_disable_calls(tmp_path):
    calls = []

    def sc(*a):
        calls.append(a)
        return subprocess.CompletedProcess(a, 0, "", "")

    svc = SystemdService("bob", tmp_path, repo=tmp_path, systemctl=sc, unit_dir=tmp_path)
    assert svc.enabled()
    svc.disable()
    u = "personal-claude-assistant-bob.service"
    assert calls == [("is-enabled", u), ("disable", u)]


def test_backend_by_platform(tmp_path):
    assert make_service("a", tmp_path, platform="linux").kind == "systemd"
    assert make_service("a", tmp_path, platform="darwin").kind == "launchd"


def test_sdnotify():
    import tempfile

    path = tempfile.mkdtemp(dir="/tmp") + "/n.sock"
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
    srv.bind(path)
    assert sdnotify.notify("READY=1", {"NOTIFY_SOCKET": path})
    assert srv.recv(100) == b"READY=1"
    assert not sdnotify.notify("X=1", {})
    assert sdnotify.watchdog_interval({"WATCHDOG_USEC": "120000000"}) == 60
    assert sdnotify.watchdog_interval({}) is None

    async def beat():
        env = {"NOTIFY_SOCKET": path, "WATCHDOG_USEC": "2000"}
        t = asyncio.create_task(sdnotify.watchdog_loop(env))
        await asyncio.sleep(0.05)
        t.cancel()

    srv.settimeout(1)
    asyncio.run(beat())
    got = {srv.recv(100) for _ in range(3)}
    assert b"READY=1" in got and b"WATCHDOG=1" in got
    srv.close()


def test_linger_and_notes(tmp_path):
    def run(cmd, **kw):
        if cmd[0] == "loginctl":
            return subprocess.CompletedProcess(cmd, 0, "Linger=no\n", "")
        return subprocess.CompletedProcess(cmd, 1, "disabled", "")

    assert linger_enabled("bob", run) is False
    assert linux_service_notes(tmp_path, run, linger=False) == []  # no units: nothing to warn about
    (tmp_path / "personal-claude-assistant-bob.service").write_text("x")
    notes = linux_service_notes(tmp_path, run, linger=False)
    assert len(notes) == 2 and "enable-linger" in notes[0] and "is not enabled" in notes[1]

    def ok(cmd, **kw):
        return subprocess.CompletedProcess(cmd, 0, "enabled", "")

    assert linux_service_notes(tmp_path, ok, linger=True) == []


def test_watchdog_loop_pings_only_when_healthy():
    import tempfile

    path = tempfile.mkdtemp(dir="/tmp") + "/n.sock"
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
    srv.bind(path)
    srv.setblocking(False)
    env = {"NOTIFY_SOCKET": path, "WATCHDOG_USEC": "100000"}  # ping every 0.05 s
    ok = [True]

    def drain() -> int:
        n = 0
        while True:
            try:
                srv.recv(100)
                n += 1
            except BlockingIOError:
                return n

    async def run() -> tuple[int, int]:
        task = asyncio.create_task(sdnotify.watchdog_loop(env, healthy=lambda: ok[0]))
        await asyncio.sleep(0.2)
        healthy_msgs = drain()
        ok[0] = False
        await asyncio.sleep(0.1)
        drain()
        await asyncio.sleep(0.2)
        unhealthy_msgs = drain()
        task.cancel()
        return healthy_msgs, unhealthy_msgs

    healthy_msgs, unhealthy_msgs = asyncio.run(run())
    assert healthy_msgs >= 2 and unhealthy_msgs == 0
