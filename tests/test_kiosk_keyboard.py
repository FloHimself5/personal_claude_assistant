"""Kiosk on-screen keyboard (kiosk/web/keyboard.js): pure logic under node, static page contract."""

import re
import shutil
import subprocess
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI

from personal_claude_assistant.kiosk.web import ASSETS, WEB, kiosk_web_router

JS_TEST = Path(__file__).parent / "js" / "keyboard_test.js"


def _read(name: str) -> str:
    return (WEB / name).read_text()


def _node() -> str:
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    return node


def test_keyboard_logic_tests_pass_under_node():
    r = subprocess.run([_node(), str(JS_TEST)], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stdout + r.stderr


def test_keyboard_js_is_valid_syntax():
    r = subprocess.run([_node(), "--check", str(WEB / "keyboard.js")], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


async def test_keyboard_asset_is_served_with_the_strict_csp():
    app = FastAPI()
    app.include_router(kiosk_web_router())
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        r = await c.get("/kiosk/keyboard.js")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/javascript")
    assert "script-src 'self'" in r.headers["content-security-policy"]
    assert "keyboard.js" in ASSETS


def test_keyboard_is_in_the_page_and_the_update_check():
    html, app = _read("index.html"), _read("app.js")
    assert (
        html.index('src="/kiosk/orb.js"')
        < html.index('src="/kiosk/keyboard.js"')
        < html.index('src="/kiosk/app.js"')
    )
    assert 'id="kb"' in html and 'data-kb="send"' in html
    assert '"/kiosk/keyboard.js"' in re.search(r"const PAGE_FILES = \[(.*?)\];", app, re.S).group(1)


def test_keyboard_strings_exist_in_both_languages():
    en, de = _read("app.js").split("    de: {", 1)
    for key in (
        "kbLabel", "kbSpace", "kbShift", "kbCaps", "kbBack", "kbLeft", "kbRight",
        "kbClose", "kbSym", "kbAbc", "kbOk", "kbNewline",
    ):  # fmt: skip
        assert re.search(rf"\b{key}:", en), key
        assert re.search(rf"\b{key}:", de), key


def test_keyboard_has_no_inline_code_navigation_or_network():
    js = _read("keyboard.js")
    assert not re.search(
        r"https?:|\bfetch\(|XMLHttpRequest|\beval\(|new Function|innerHTML|setAttribute\(\"style\"", js
    )
    assert not re.search(r"location\.|history\.|window\.open|\.href", js)
    assert "preventDefault" in js and '"pointerdown"' in js  # keys act on pointerdown, the input keeps focus
    assert "requestSubmit" in js and 'dispatchEvent(new Event("input"' in js


def test_keyboard_css_animates_only_transform_and_opacity_and_respects_reduced_motion():
    css = _read("style.css")
    block = css[css.index("/* on-screen keyboard") : css.index("@media (prefers-reduced-motion")]
    for m in re.finditer(r"transition:\s*([^;}]*)", block):
        props = re.findall(r"(?:^|,)\s*([a-z-]+)", m.group(1))
        assert set(props) <= {"transform", "opacity"}, m.group(0)
    assert "var(--" in block and not re.search(
        r"#[0-9a-fA-F]{3,6}\b(?!.*0009)", block.replace("#kb", "").replace("#0009", "")
    )
    assert ":hover" not in block
    assert "min-height: 44px" in block
    assert "animation: none !important; transition: none !important" in css  # the global reduced-motion rule


def test_keyboard_inputs_declare_their_purpose():
    app = _read("app.js")
    assert 'inp.dataset.kb = "add"' in app and 'inp.dataset.kb = "start"' in app
    assert "KB.hide()" in app and 'KB.show($("chat-text"))' in app


def test_the_forms_own_button_closes_the_keyboard_on_click_at_every_size():
    app = _read("app.js")  # real taps: tests/test_kiosk_keyboard_tap.py
    down = app[app.index("lastPointerAt = Date.now();") :]
    assert down.index("if (isKbSubmit(n)) return;") < down.index("KB.hide();")
    assert "if (KB.isOpen() && isKbSubmit(ev.target)) KB.hide();" in app
    assert "smallScreen" not in app


def test_keys_type_the_shifted_character():
    assert "typeChar(applyShift(key," in _read("keyboard.js")
