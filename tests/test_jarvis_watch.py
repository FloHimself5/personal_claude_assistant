"""scripts/jarvis_watch.py: edge-triggered alerts against a fake local HTTP server; sinks use fake runners."""

from __future__ import annotations

import importlib.util
import json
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
