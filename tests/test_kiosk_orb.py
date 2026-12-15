"""Kiosk orb (kiosk/web/orb.js): a port of the app's Orb.kt / OrbMorph.kt / OrbLogic.kt.

The ported app unit tests live in tests/js/orb_test.js and run under node when it is installed."""

import re
import shutil
import subprocess
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI

from personal_claude_assistant.kiosk.web import ASSETS, WEB, kiosk_web_router

JS_TEST = Path(__file__).parent / "js" / "orb_test.js"


def test_orb_ported_app_tests_pass_under_node():
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    r = subprocess.run([node, str(JS_TEST)], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stdout + r.stderr


def test_orb_js_is_valid_syntax():
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    r = subprocess.run([node, "--check", str(WEB / "orb.js")], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


async def test_orb_asset_is_served_as_javascript_with_the_strict_csp():
    app = FastAPI()
    app.include_router(kiosk_web_router())
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        r = await c.get("/kiosk/orb.js")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/javascript")
    assert "script-src 'self'" in r.headers["content-security-policy"]
    assert ASSETS["orb.js"].startswith("text/javascript")


def test_orb_js_is_self_contained_and_exposes_the_contract():
    js = (WEB / "orb.js").read_text()
    assert not re.search(r"https?:|wss?:|//cdn|\bfetch\(|XMLHttpRequest|import\(|\beval\(|new Function", js)
    assert "root.JarvisOrb = api" in js
    for name in ("setState(", "setLevel(", "setAgents(", "setReducedMotion(", "setDiameter(", "destroy("):
        assert name in js, name
    assert "requestAnimationFrame" in js and "visibilitychange" in js and "devicePixelRatio" in js
    assert "KIOSK_STATES" in js and "FROZEN_LEVEL" in js


def test_page_loads_orb_before_app_and_draws_on_a_canvas():
    html = (WEB / "index.html").read_text()
    assert html.index('src="/kiosk/orb.js"') < html.index('src="/kiosk/app.js"')
    assert '<canvas id="orb"' in html
    app = (WEB / "app.js").read_text()
    assert "JarvisOrb.create(" in app and "orb.setLevel(" in app
    css = (WEB / "style.css").read_text()
    assert "@keyframes breathe" not in css  # the CSS orb is gone
