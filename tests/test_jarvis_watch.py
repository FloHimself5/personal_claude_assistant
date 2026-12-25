"""scripts/jarvis_watch.py: edge-triggered alerts against a fake local HTTP server; sinks use fake runners."""

from __future__ import annotations

import importlib.util
import json
import plistlib
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

spec = importlib.util.spec_from_file_location(
    "jarvis_watch", Path(__file__).parent.parent / "scripts" / "jarvis_watch.py"
)
jw = importlib.util.module_from_spec(spec)
sys.modules["jarvis_watch"] = jw
spec.loader.exec_module(jw)


class _Fake:
    def __init__(self) -> None:
        self.status = 200
        outer = self

        class H(BaseHTTPRequestHandler):
            def do_GET(self):
                code = outer.status if self.path.startswith("/healthz") else 404
                if "ready=1" in self.path and outer.status == 200 and not getattr(outer, "ready", True):
                    code = 503
                self.send_response(code)
                self.end_headers()
                self.wfile.write(b"{}")

            def log_message(self, *a):
                pass

        self.srv = HTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.srv.server_port}"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def close(self) -> None:
        self.srv.shutdown()


def _cfg(url: str, **kw) -> dict:
    return {
        "server": url,
        "failures": 3,
        "timeout": 1.0,
        "ntfy_url": "https://ntfy.invalid/secret-topic",
        "webhook_url": "https://hook.invalid/x",
        **kw,
    }


def test_down_alerts_once_then_recovery(tmp_path):
    fake = _Fake()
    posts: list[tuple[str, bytes, dict]] = []
    runs: list[list[str]] = []
    state = tmp_path / "s.json"

    def go():
        return jw.run_once(
            _cfg(fake.url),
            state,
            post=lambda u, b, h: posts.append((u, b, h)),
            run=runs.append,
            platform="darwin",
        )

    try:
        assert go() is None  # healthy
        fake.status = 500
        assert [go(), go()] == [None, None]  # below threshold
        assert go() == "down"
        assert [go(), go(), go()] == [None, None, None]  # no alert storm
        assert len(runs) == 1 and runs[0][0] == "osascript"
        assert [p[0] for p in posts] == ["https://ntfy.invalid/secret-topic", "https://hook.invalid/x"]
        assert posts[0][2]["Priority"] == "urgent"
        assert json.loads(posts[1][1])["status"] == "down"
        fake.status = 200
        assert go() == "up"
        assert go() is None
        assert len(runs) == 2 and posts[-1][2]["Content-Type"] == "application/json"
        assert json.loads(posts[-1][1])["status"] == "up"
    finally:
        fake.close()


def test_blip_below_threshold_never_alerts(tmp_path):
    fake = _Fake()
    posts: list = []
    state = tmp_path / "s.json"
    try:
        for status in (500, 500, 200, 500, 500, 200):
            fake.status = status
            jw.run_once(
                _cfg(fake.url), state, post=lambda *a: posts.append(a), run=lambda c: None, platform="linux"
            )
        assert posts == []
    finally:
        fake.close()


def test_unreachable_server_is_a_failure(tmp_path):
    assert jw.check("http://127.0.0.1:1", timeout=0.5) is False


def test_require_ready(tmp_path):
    fake = _Fake()
    try:
        assert jw.check(fake.url, 1.0, require_ready=True)
        fake.ready = False
        assert jw.check(fake.url, 1.0) and not jw.check(fake.url, 1.0, require_ready=True)
    finally:
        fake.close()


def test_macos_sink_skipped_off_darwin_and_failing_sink_isolated(capsys):
    runs: list = []
    assert jw.send_macos("t", "m", runs.append, platform="linux") is False and runs == []
    jw.send_macos('a"b', "m\\", runs.append, platform="darwin")
    assert '\\"' in runs[0][2]

    def boom(url, body, headers):
        raise OSError("secret-topic leaked?")

    got = jw.notify_all(
        "down", "http://h.invalid", jw.State(3, True, 0.0), 60.0, _cfg("x", macos=False), post=boom
    )
    err = capsys.readouterr().err
    assert got == [] and "OSError" in err and "secret-topic" not in err


def test_step_is_pure_edge_trigger():
    s, e = jw.step(jw.State(), False, 2, 10.0)
    assert e is None
    s, e = jw.step(s, False, 2, 20.0)
    assert e == "down" and s.since == 10.0
    s, e = jw.step(s, False, 2, 30.0)
    assert e is None
    s, e = jw.step(s, True, 2, 40.0)
    assert e == "up" and s == jw.State()


# ---- install / uninstall (nothing real is touched: a home folder below tmp_path, a fake runner) ----


class _Calls:
    def __init__(self, fail: str = "", pgrep: str = "") -> None:
        self.cmds: list[list[str]] = []
        self.fail, self.pgrep = fail, pgrep

    def __call__(self, cmd):
        self.cmds.append(cmd)
        if cmd[0] == "pgrep":
            return subprocess.CompletedProcess(cmd, 0, self.pgrep, "")
        gone = cmd[:2] == ["launchctl", "print"]
        bad = gone or (self.fail and self.fail in cmd)
        return subprocess.CompletedProcess(cmd, int(bool(bad)), "", "nope" if bad else "")

    def ran(self, *start: str) -> bool:
        return any(c[: len(start)] == list(start) for c in self.cmds)


def _installer(home: Path, platform: str, calls: _Calls) -> object:
    return jw.Installer(home=home, platform=platform, call=calls, sleep=lambda s: None, uid=501)


def test_install_on_macos_and_uninstall(tmp_path, capsys):
    calls = _Calls(pgrep="4242 python3 scripts/jarvis_watch.py --server x --loop 60\n")
    inst = _installer(tmp_path, "darwin", calls)
    args = ["install", "--server", "https://h.example", "--ntfy-url", "https://n.example/secret-topic"]
    assert jw.main(args, inst) == 0
    out = capsys.readouterr().out
    assert "secret-topic" not in out and "kill 4242" in out
    plist = plistlib.loads(inst.unit.read_bytes())
    assert plist["RunAtLoad"] and plist["KeepAlive"]
    assert plist["ProgramArguments"][1:] == [
        str(inst.script), "--config", str(inst.config), "--loop", "60",
    ]  # fmt: skip
    assert b"secret-topic" not in inst.unit.read_bytes()
    assert inst.config.stat().st_mode & 0o777 == 0o600
    assert json.loads(inst.config.read_text())["ntfy_url"] == "https://n.example/secret-topic"
    assert inst.script.read_text() == Path(jw.__file__).read_text()
    assert calls.ran("launchctl", "bootstrap", "gui/501", str(inst.unit))
    assert not calls.ran("kill")
    # again, without arguments: the settings are kept, a flag changes one of them
    assert jw.main(["install", "--failures", "5", "--loop", "30"], inst) == 0
    cfg = json.loads(inst.config.read_text())
    assert cfg["server"] == "https://h.example" and cfg["failures"] == 5
    assert plistlib.loads(inst.unit.read_bytes())["ProgramArguments"][-1] == "30"
    assert jw.main(["uninstall"], inst) == 0
    assert not inst.unit.exists() and not inst.script.exists() and inst.config.exists()
    assert calls.ran("launchctl", "bootout")


def test_install_on_linux(tmp_path, capsys):
    calls = _Calls()
    inst = _installer(tmp_path, "linux", calls)
    assert (
        jw.main(["install", "--server", "https://h.example", "--webhook-url", "https://w.example/x"], inst)
        == 0
    )
    text = inst.unit.read_text()
    assert "Restart=always" in text and "WantedBy=default.target" in text and f'"{inst.script}"' in text
    assert calls.ran("systemctl", "--user", "enable") and calls.ran("systemctl", "--user", "restart")
    assert "enable-linger" in capsys.readouterr().out
    assert jw.main(["uninstall"], inst) == 0
    assert not inst.unit.exists() and calls.ran("systemctl", "--user", "disable", "--now")


def test_dry_run_changes_nothing(tmp_path, capsys):
    for platform in ("darwin", "linux"):
        calls = _Calls()
        inst = _installer(tmp_path, platform, calls)
        args = [
            "install",
            "--dry-run",
            "--server",
            "https://h.example",
            "--ntfy-url",
            "https://n.example/secret",
        ]
        assert jw.main(args, inst) == 0
        assert jw.main(["uninstall", "--dry-run"], inst) == 0
        out = capsys.readouterr().out
        assert str(inst.unit) in out and "would run" in out and "n.example/secret" not in out
        assert not any(c[0] in ("launchctl", "systemctl") for c in calls.cmds)
    assert list(tmp_path.iterdir()) == []


def test_install_refuses_what_cannot_work(tmp_path, capsys):
    import pytest

    for platform, args in (
        ("linux", ["install", "--server", "https://h.example"]),  # no way to alert there
        ("darwin", ["install"]),  # no server
        ("win32", ["install", "--server", "https://h.example"]),
    ):
        with pytest.raises(SystemExit):
            jw.main(args, _installer(tmp_path, platform, _Calls()))
    failing = _installer(tmp_path, "darwin", _Calls(fail="bootstrap"))
    assert jw.main(["install", "--server", "https://h.example"], failing) == 1
    assert "failed: nope" in capsys.readouterr().err
