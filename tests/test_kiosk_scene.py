"""Kiosk idle sky (kiosk/web/scene.js): pure logic under node, page wiring, no requests."""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

from personal_claude_assistant.kiosk.web import ASSETS, WEB

JS_TEST = Path(__file__).parent / "js" / "scene_test.js"


def _read(name: str) -> str:
    return (WEB / name).read_text(encoding="utf-8")


def test_scene_logic_tests_pass_under_node():
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed")
    r = subprocess.run([node, str(JS_TEST)], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stdout + r.stderr


def test_scene_is_registered_in_the_page_and_the_update_check():
    assert "scene.js" in ASSETS
    html = _read("index.html")
    assert html.index("/kiosk/sky.js") < html.index("/kiosk/scene.js") < html.index("/kiosk/idle.js")
    files = _read("app.js").split("const PAGE_FILES", 1)[1].split("]", 1)[0]
    assert '"/kiosk/scene.js"' in files


def test_scene_draws_locally_only_and_without_webgl():
    js = _read("scene.js")
    for bad in (
        "fetch(",
        "XMLHttpRequest",
        "http://",
        "https://",
        "webgl",
        "eval(",
        "innerHTML",
        "new Image",
    ):
        assert bad not in js, bad


def test_idle_shows_one_line_at_most_and_nothing_private():
    app = _read("app.js")
    idle = app.split("function renderIdle()", 1)[1].split("shiftIdle();", 1)[0]
    assert "pickLine(" in idle and "!line && glance ? weatherLine" in idle  # the line replaces the weather
    call = re.sub(r"//.*", "", idle.split("pickLine({", 1)[1].split("});", 1)[0])
    assert set(re.findall(r"(\w+):", call)) == {
        "now",
        "kindOf",
        "timerLeft",
        "timerText",
        "deps",
        "lights",
        "hourly",
        "days",
    }
    for private in ("messages", "calendar", "mail", "todos"):
        assert private not in call
    assert "#idle.idle-night #idle-weather" in _read("idle.css")  # by night only the line that matters


def test_the_night_look_for_lamps_is_rare():
    app = _read("app.js")
    late = app.split("async function lateLights()", 1)[1].split("\n  }", 1)[0]
    assert "hour < 23 && hour >= 5" in late and "600000" in late and "document.hidden" in late
