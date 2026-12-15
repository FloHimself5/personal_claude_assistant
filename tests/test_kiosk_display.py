"""Kiosk screen brightness: display module (fake runner), routes, page static checks.

Untested: a real gdbus/PowerDevil, a browser (clicks, timers, localStorage), the Deck's actual screen."""

import re
import shutil
import subprocess
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI
from test_kiosk import clock, pair, parts  # noqa: F401  (fixtures)

from personal_claude_assistant.app_api.api import PREFIX, app_api_router
from personal_claude_assistant.app_api.devices import ROLE_KIOSK
from personal_claude_assistant.app_api.kiosk_routes import KIOSK_ROUTES
from personal_claude_assistant.config import Settings
from personal_claude_assistant.kiosk.display import LEVELS, KioskDisplay
from personal_claude_assistant.kiosk.web import WEB


class Fake:
    """Fake gdbus: brightness max 10000, records calls."""

    def __init__(self, current=5000, fail=False):
        self.current, self.fail, self.calls = current, fail, []

    async def __call__(self, argv, env):
        self.calls.append((argv, dict(env)))
        if self.fail:
            return 1, ""
        method = argv[argv.index("--method") + 1].rsplit(".", 1)[1]
        if method == "brightnessMax":
            return 0, "(10000,)\n"
        if method == "brightness":
            return 0, f"({self.current},)\n"
        self.current = int(argv[-1])
        return 0, "()\n"


def disp(fake, enabled=True):
    return KioskDisplay(enabled, runner=fake, platform="linux")


async def test_percent_math_and_fixed_argv():
    f = Fake(7500)
    d = disp(f)
    assert await d.get_percent() == 75
    assert await d.set_percent(25) == 25 and f.current == 2500
    argv, _ = f.calls[-1]
    assert argv[:4] == ["gdbus", "call", "--session", "--dest"] and argv[-1] == "2500"
    assert isinstance(argv, list) and all(isinstance(a, str) for a in argv)  # no shell string


async def test_clamp_never_zero():
    f = Fake()
    d = disp(f)
    assert await d.set_percent(0) == 1 and f.current == 100
    assert await d.set_percent(500) == 100 and f.current == 10000
    f.current = 0
    assert await d.get_percent() == 1


async def test_failure_is_unavailable():
    d = disp(Fake(fail=True))
    assert await d.get_percent() is None and await d.set_percent(50) is None


async def test_not_linux_is_unavailable_without_calling():
    f = Fake()
    d = KioskDisplay(True, runner=f, platform="darwin")
    assert await d.get_percent() is None and await d.set_percent(50) is None and f.calls == []


async def test_missing_gdbus_and_timeout_are_unavailable():
    async def missing(argv, env):
        raise FileNotFoundError("gdbus")

    async def slow(argv, env):
        raise TimeoutError

    assert await KioskDisplay(True, runner=missing, platform="linux").get_percent() is None
    assert await KioskDisplay(True, runner=slow, platform="linux").set_percent(50) is None


async def test_session_bus_address_is_derived(monkeypatch):
    monkeypatch.delenv("DBUS_SESSION_BUS_ADDRESS", raising=False)
    monkeypatch.setenv("XDG_RUNTIME_DIR", "/run/user/1000")
    f = Fake()
    await disp(f).get_percent()
    assert f.calls[0][1]["DBUS_SESSION_BUS_ADDRESS"] == "unix:path=/run/user/1000/bus"
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", "unix:path=/x")
    f2 = Fake()
    await disp(f2).get_percent()
    assert f2.calls[0][1]["DBUS_SESSION_BUS_ADDRESS"] == "unix:path=/x"


def test_config_default_off():
    assert Settings().kiosk.display_control is False
    example = (Path(__file__).parent.parent / "config.example.yaml").read_text()
    assert "display_control: false" in example


def client_for(ch, devices, clock, tmp_path, display):  # noqa: F811
    app = FastAPI()
    app.include_router(
        app_api_router(
            ch, devices, version="1", clock=clock, wall=clock, inbox=tmp_path / "i", display=display
        )
    )
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")


def test_routes_on_allow_list():
    assert ("GET", "/kiosk/display") in KIOSK_ROUTES and ("POST", "/kiosk/display") in KIOSK_ROUTES


async def test_routes_with_kiosk_token(parts, clock, tmp_path):  # noqa: F811
    ch, devices = parts
    auth, _, _ = pair(devices, "Deck", ROLE_KIOSK)
    f = Fake(5000)
    async with client_for(ch, devices, clock, tmp_path, disp(f)) as c:
        r = await c.get(f"{PREFIX}/kiosk/display", headers=auth)
        assert r.status_code == 200
        assert r.json() == {"available": True, "percent": 50, "levels": list(LEVELS)}
        r = await c.post(f"{PREFIX}/kiosk/display", json={"percent": 75}, headers=auth)
        assert r.status_code == 200 and r.json()["percent"] == 75 and f.current == 7500
        for bad in (0, 101, -5, "50", 50.5, None, True):
            r = await c.post(f"{PREFIX}/kiosk/display", json={"percent": bad}, headers=auth)
            assert r.status_code == 400, bad
        assert (await c.post(f"{PREFIX}/kiosk/display", json={}, headers=auth)).status_code == 400
        assert f.current == 7500


async def test_routes_off_by_default_and_on_failure(parts, clock, tmp_path):  # noqa: F811
    ch, devices = parts
    auth, _, _ = pair(devices, "Deck", ROLE_KIOSK)
    for display in (None, disp(Fake(), enabled=False), disp(Fake(fail=True))):
        async with client_for(ch, devices, clock, tmp_path, display) as c:
            r = await c.get(f"{PREFIX}/kiosk/display", headers=auth)
            assert r.status_code == 200 and r.json()["available"] is False and r.json()["percent"] is None
            r = await c.post(f"{PREFIX}/kiosk/display", json={"percent": 50}, headers=auth)
            assert r.status_code == 404
    off = Fake()
    async with client_for(ch, devices, clock, tmp_path, disp(off, enabled=False)) as c:
        await c.post(f"{PREFIX}/kiosk/display", json={"percent": 50}, headers=auth)
    assert off.calls == []


async def test_routes_need_a_token(parts, clock, tmp_path):  # noqa: F811
    ch, devices = parts
    async with client_for(ch, devices, clock, tmp_path, disp(Fake())) as c:
        assert (await c.get(f"{PREFIX}/kiosk/display")).status_code == 401


def test_page_static_checks():
    html = (WEB / "index.html").read_text()
    js = (WEB / "app.js").read_text()
    ids = set(re.findall(r'id="([^"]+)"', html))
    assert {"sun", "idle-sun", "screen", "screen-levels", "screen-close", "screen-title"} <= ids
    assert html.index('id="sun"') < html.index('id="gear"')  # next to the gear
    assert "const SCREEN_LEVELS = [10, 25, 50, 75, 100];" in js
    assert "jarvis.kiosk.screen" in js and "/kiosk/display" in js
    assert len(re.findall(r"\bscreen_title:", js)) == 2  # DE and EN
    assert not re.search(r"<script(?![^>]*\bsrc=)[^>]*>|\son\w+=|style=", html)
    assert not re.search(r"location\.(assign|replace|reload)|location(\.href)?\s*=[^=]|history\.", js)


def test_page_parses():
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    r = subprocess.run([node, "--check", str(WEB / "app.js")], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
