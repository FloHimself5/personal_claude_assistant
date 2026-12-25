"""Kiosk tiles (kiosk/web/tiles.js): rearranging, weather days, guest Wi-Fi QR, instant refresh.
Pure logic under node, plus the static page contract."""

import re
import shutil
import subprocess
from pathlib import Path

import pytest

from personal_claude_assistant.app_api.kiosk_routes import KIOSK_ROUTES
from personal_claude_assistant.kiosk.web import ASSETS, WEB
from personal_claude_assistant.kiosk.wifi import qr_svg

JS_TEST = Path(__file__).parent / "js" / "tiles_test.js"


def _read(name: str) -> str:
    return (WEB / name).read_text()


def _node() -> str:
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    return node


def test_tiles_logic_tests_pass_under_node(tmp_path):
    svg = tmp_path / "qr.svg"  # the server's real QR markup must pass the page's whitelist
    svg.write_text(qr_svg("WIFI:T:WPA;S:GuestNet;P:correct-horse-battery;;"))
    r = subprocess.run([_node(), str(JS_TEST), str(svg)], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stdout + r.stderr


def test_tiles_js_is_valid_syntax():
    r = subprocess.run([_node(), "--check", str(WEB / "tiles.js")], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


def test_tiles_js_is_served_loaded_and_part_of_the_update_check():
    assert ASSETS["tiles.js"].startswith("text/javascript")
    html, app = _read("index.html"), _read("app.js")
    assert (
        html.index('src="/kiosk/idle.js"')
        < html.index('src="/kiosk/tiles.js"')
        < html.index('src="/kiosk/app.js"')
    )
    files = re.search(r"const PAGE_FILES = \[(.*?)\];", app, re.S).group(1)
    assert '"/kiosk/tiles.js"' in files


def test_ids_used_by_tiles_js_exist_in_the_page():
    html, js = _read("index.html"), _read("tiles.js")
    ids = set(re.findall(r'id="([^"]+)"', html))
    used = set(re.findall(r'\$\("([^"]+)"\)', js))
    assert used and used <= ids, used - ids
    for needle in (
        'id="tiles-done"',
        'id="set-tiles-reset"',
        'id="set-wifi-row" hidden',
        'id="wifi" role="dialog"',
    ):
        assert needle in html, needle


def test_tiles_strings_in_both_languages_and_merged_into_the_page_table():
    js, app = _read("tiles.js"), _read("app.js")
    en, de = js.split("    de: {", 1)
    for key in (
        "tiles_done",
        "set_tiles_reset",
        "wx_today",
        "wx_tomorrow",
        "wifi_show",
        "wifi_pass_show",
        "wifi_err",
    ):
        assert re.search(rf"\b{key}:", en) and re.search(rf"\b{key}:", de), key
    assert "Object.assign(T.en, window.JarvisTiles.STRINGS.en)" in app
    assert "Object.assign(T.de, window.JarvisTiles.STRINGS.de)" in app
    html = _read("index.html")
    for key in re.findall(r'data-i18n="((?:tiles|set_tiles|wifi)[a-z_]*)"', html):
        assert re.search(rf"\b{key}:", en), key


def test_tiles_js_fetches_only_the_wifi_route_through_api_and_never_navigates():
    js = _read("tiles.js")
    assert "fetch(" not in js and "XMLHttpRequest" not in js and "WebSocket" not in js
    paths = set(re.findall(r'h\.api\(\s*"(/[a-z/]+)', js))
    assert paths == {"/kiosk/wifi"}
    assert ("GET", "/kiosk/wifi") in KIOSK_ROUTES
    assert "quiet: true" in js and 'cache: "no-store"' in js  # a 404 hides the row; never a cached password
    assert not re.search(r"location\.|history\.|window\.open|\beval\(|new Function", js)


def test_server_svg_is_parsed_and_rebuilt_never_inserted_as_markup():
    js = _read("tiles.js")
    for name in ASSETS:  # no raw markup sink anywhere in the page
        if name.startswith("manrope"):
            continue
        text = _read(name)
        assert not re.search(
            r"\.(inner|outer)HTML|insertAdjacentHTML|createContextualFragment|document\.write", text
        ), name
    assert 'parseFromString(text, "image/svg+xml")' in js
    assert "checkSvg(svg)" in js and "createElementNS(svg.namespaceURI" in js
    tags = re.search(r"SVG_TAGS = new Set\(\[(.*?)\]\)", js).group(1)
    assert set(re.findall(r'"(\w+)"', tags)) == {"svg", "rect", "path"}
    attrs = re.search(r"const SVG_ATTRS = \{(.*?)\n  \};", js, re.S).group(1)
    names = set(re.findall(r'^\s*"?([\w-]+)"?:', attrs, re.M))
    allowed = "xmlns viewBox width height x y d fill shape-rendering transform role aria-label"
    assert names <= set(allowed.split())
    assert not any(n.startswith("on") or "href" in n or n == "style" for n in names)


def test_password_is_shown_briefly_and_never_stored():
    js = _read("tiles.js")
    assert "PASS_MS = 20000" in js and "WIFI_MS = 60000" in js
    body = js[js.index("// ----- guest Wi-Fi") : js.index("// ----- instant refresh")]
    assert "store.set" not in body and "console." not in body
    assert "secret = null" in body  # forgotten on close
    assert "onIdle() { endEdit(); closeWifi(); }" in js


def test_order_is_saved_as_tile_ids_and_reset_from_settings():
    js = _read("tiles.js")
    assert 'ORDER_KEY = "jarvis.kiosk.tiles.order"' in js
    assert "h.store.set(ORDER_KEY, JSON.stringify(tiles().map(idOf)))" in js
    assert "h.store.del(ORDER_KEY)" in js
    assert "setPointerCapture" in js and "pointercancel" in js
    assert "if (press || drag) return; // a second finger is ignored" in js


def test_app_hooks_close_edit_mode_reset_the_weather_day_and_refresh_after_replies():
    app = _read("app.js")
    assert "TILES.replyArrived();" in app
    render = app[app.index("  function render(m) {") : app.index("  async function loadHistory(")]
    echo = render.index("else if (echo !== null)")
    assert render.index("TILES.replyArrived();") > echo  # the voice echo is "I heard", not a reply
    assert "TILES.panelClosed();" in app and "TILES.endEdit();" in app and "TILES.onIdle();" in app
    assert "TILES.checkWifi();" in app and "TILES.closeWifi();" in app
    assert "setInterval(loadTiles, TILE_MS);" in app  # the 30 s refresh stays
    load = app[app.index("  async function loadTiles() {") : app.index("  function tileLines(")]
    assert "renderTiles();" in load  # the cache renders after every refresh


def test_css_motion_reduced_motion_and_touch_targets():
    css = _read("style.css")
    assert "@keyframes wiggle" in css and "#tiles.editing .tile.lift" in css
    reduced = css[css.index("@media (prefers-reduced-motion: reduce)") :]
    assert "#tiles.editing .tile:not(.lift) { outline:" in reduced  # an outline instead of the wiggle
    assert "touch-action: none" in css and "touch-action: pan-y" in css
    assert re.search(r"\.done-pill \{[^}]*min-height: 56px", css)
    assert re.search(r"\.wxarrow \{[^}]*min-height: 64px", css)
    assert re.search(r"\.wifi-side button \{[^}]*min-height: 72px", css)
