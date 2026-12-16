"""Kiosk idle screen (kiosk/web/idle.js + idle.css): pure logic under node, static page contract."""

import re
import shutil
import subprocess
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI

from personal_claude_assistant.kiosk.web import ASSETS, WEB, kiosk_web_router

JS_TEST = Path(__file__).parent / "js" / "idle_test.js"


def _read(name: str) -> str:
    return (WEB / name).read_text()


def _node() -> str:
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    return node


def test_idle_logic_tests_pass_under_node():
    r = subprocess.run([_node(), str(JS_TEST)], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stdout + r.stderr


def test_idle_js_is_valid_syntax():
    r = subprocess.run([_node(), "--check", str(WEB / "idle.js")], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


async def test_idle_assets_are_served_with_the_strict_csp():
    app = FastAPI()
    app.include_router(kiosk_web_router())
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        js = await c.get("/kiosk/idle.js")
        css = await c.get("/kiosk/idle.css")
    assert js.status_code == 200 and js.headers["content-type"].startswith("text/javascript")
    assert css.status_code == 200 and css.headers["content-type"].startswith("text/css")
    assert "script-src 'self'" in js.headers["content-security-policy"]
    assert "idle.js" in ASSETS and "idle.css" in ASSETS


def test_idle_is_in_the_page_and_the_update_check():
    html, app = _read("index.html"), _read("app.js")
    assert (
        html.index('src="/kiosk/keyboard.js"')
        < html.index('src="/kiosk/idle.js"')
        < html.index('src="/kiosk/app.js"')
    )
    assert html.index('href="/kiosk/style.css"') < html.index('href="/kiosk/idle.css"')
    files = re.search(r"const PAGE_FILES = \[(.*?)\];", app, re.S).group(1)
    assert '"/kiosk/idle.js"' in files and '"/kiosk/idle.css"' in files
    for el_id in ('id="idle"', 'id="idle-block"', 'id="idle-time"', 'id="settings-body"', 'id="set-dim"'):
        assert el_id in html, el_id


def test_app_js_only_hooks_into_idle_js():
    app = _read("app.js")
    assert "window.JarvisIdle.create(" in app
    assert "Object.assign(T.en, window.JarvisIdle.STRINGS.en)" in app
    assert "Object.assign(T.de, window.JarvisIdle.STRINGS.de)" in app
    for hook in (
        "IDLE.tick()",
        "IDLE.renderSettings()",
        "IDLE.display(on)",
        "IDLE.ownsScreen()",
        "function autoRecord()",
    ):
        assert hook in app, hook


def test_idle_strings_exist_in_both_languages():
    js = _read("idle.js")
    en, de = js.split("    de: {", 1)
    en = en.split("    en: {", 1)[1]
    de = de.split("\n    },", 1)[0]
    keys_en = set(re.findall(r"\b(idle_\w+):", en))
    keys_de = set(re.findall(r"\b(idle_\w+):", de))
    assert keys_en == keys_de and len(keys_en) >= 15
    for key in ("idle_style", "idle_voice", "idle_voice_hint", "idle_night_bri", "idle_day_bri", "idle_mic"):
        assert key in keys_en, key


def test_idle_css_animates_only_transform_and_opacity_and_respects_reduced_motion():
    css = _read("idle.css")
    for name, body in re.findall(r"@keyframes\s+([\w-]+)\s*\{(.*?\})\s*\}", css, re.S):
        props = set(re.findall(r"([a-z-]+)\s*:", body))
        assert props <= {"transform", "opacity"}, (name, props)
    for value in re.findall(r"transition:\s*([^;}]+)", css):
        for part in re.sub(r"\([^)]*\)", "", value).split(","):
            assert part.strip().split()[0] in {"transform", "opacity", "none"}, value
    assert "@media (prefers-reduced-motion: reduce)" in css
    assert "#idle.idle-night #idle-deps" in css  # night idle: clock and date only
    assert "#idle.waking .idle-scene" in css  # the scene fades with the wake animation


def test_idle_js_is_csp_safe_and_never_navigates():
    js = _read("idle.js")
    for bad in (
        "eval(",
        "new Function",
        "innerHTML",
        'setAttribute("style"',
        "location.",
        "window.open",
        "href",
    ):
        assert bad not in js, bad
    assert (
        "fetch(" not in js
    )  # display + glance come through app.js hooks (GET /kiosk/glance, /kiosk/display)
    assert "MediaRecorder" not in js  # wake on voice only measures levels
    assert "AnalyserNode" in js or "createAnalyser" in js
    assert "requestAnimationFrame" in js and "document.hidden" in js
    assert "prefers-reduced-motion" not in js  # reduced motion comes from app.js's calm()
    for route in re.findall(r"/api/v1[\w/]*|\"/kiosk/[\w/]+\"", js):
        assert route in ('"/kiosk/display"', '"/kiosk/glance"'), route


def test_idle_html_has_no_inline_code():
    html = _read("index.html")
    assert "<script>" not in html and "<style" not in html and " onclick=" not in html


def test_idle_screen_shows_no_gear_or_brightness_button():
    """The idle screen is only a clock scene: settings and brightness appear on the home screen after a touch."""
    from pathlib import Path

    css = (
        Path(__file__).resolve().parents[1] / "src/personal_claude_assistant/kiosk/web/idle.css"
    ).read_text()
    rule = css.split("The idle screen shows no controls", 1)[1]
    assert "#idle .idle-gear" in rule and "#idle .idle-sun" in rule and "display: none" in rule
