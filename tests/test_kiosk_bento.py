"""Kiosk page layout "Bento": orb stage + glance tiles that grow into their panels (kiosk/web)."""

import re
import shutil
import subprocess

import pytest

from personal_claude_assistant.app_api.kiosk_routes import KIOSK_ROUTES
from personal_claude_assistant.kiosk.web import ASSETS, WEB

PANELS = ("today", "weather", "shopping", "lights", "plugs", "timer")  # grid order; History is gone
TILE_KEYS = (
    "tile_on",
    "tile_alloff",
    "tile_plugs",
    "tile_newtimer",
    "tile_shopempty",
    "tile_more",
    "tile_next",
    "tile_left",
    "wx_min",
    "wx_max",
    "wx_rain",
    "wx_sky",
    "wx_hourly",
    "wx_none",
    "sky_clear",
    "sky_partly",
    "sky_cloud",
    "sky_rain",
    "sky_snow",
    "sky_storm",
    "sky_fog",
    "set_deps",
    "set_lines",
    "set_reset",
    "set_nolines",
)


def _read(name: str) -> str:
    return (WEB / name).read_text(encoding="utf-8")


def _section(html: str, start: str, end: str) -> str:
    return html.split(start, 1)[1].split(end, 1)[0]


def test_every_panel_has_a_tile_and_a_panel_function():
    html, js = _read("index.html"), _read("app.js")
    for name in PANELS:
        assert f'id="tile-{name}"' in html, name
        assert re.search(rf'id="tile-{name}" class="tile" data-panel="{name}"', html), name
        assert re.search(rf"\b{name}: p[A-Z]\w+", js), name  # openPanel's table
    assert ".tile[data-panel]" in js and ".chip[data-panel]" not in js
    ids = set(re.findall(r'id="([^"]+)"', html))
    used = set(re.findall(r'\$\("([^"]+)"\)', js))
    assert {i for i in used if i.startswith("tile-")} <= ids


def test_layout_keeps_the_talk_control_outside_the_panel_area():
    html = _read("index.html")
    stage = _section(html, '<div id="stage">', '<div id="side">')
    side = _section(html, '<div id="side">', 'id="exit-corner"')
    for i in ("orb", "orb-state", "heard", "heard-label", "you", "say", "talk", "chat-form"):
        assert f'id="{i}"' in stage, i  # the stage stays usable while a panel is open
    assert 'id="drawer"' in side and 'id="tiles"' in side  # a tile grows into its panel in place
    assert 'id="scrim"' not in html  # nothing covers the talk control
    assert html.index('id="home-clock"') < html.index('id="state"')  # wake: the idle clock flies here
    assert html.index('id="sun"') < html.index('id="gear"')


def test_tile_strings_exist_in_both_languages():
    en, de = _read("app.js").split("    de: {", 1)
    for key in TILE_KEYS:
        assert re.search(rf"\b{key}:", en), key
        assert re.search(rf"\b{key}:", de), key


def test_tiles_reuse_the_panel_feeds_quietly_and_refresh_every_30_s():
    js = _read("app.js")
    allowed = {p for _, p in KIOSK_ROUTES}
    for path in ('"/kitchen/shopping"', '"/home"', '"/plugs"'):
        assert f"feed({path}" in js, path
        base = path.strip('"').split("?")[0]
        assert base in allowed, base
    assert "{ quiet: true }); // an optional feed" in js  # a refused tile feed never unpairs the kiosk
    assert "const TILE_MS = 30000;" in js and "setInterval(loadTiles, TILE_MS)" in js
    loader = js.split("async function loadTiles()", 1)[1].split("\n  }\n", 1)[0]
    assert '$("idle").hidden' in loader and "document.hidden" in loader  # only while home is on screen
    for cache in (
        "tileCache.shop = items",
        "tileCache.home = ",
        "tileCache.plugs = plugs",
    ):
        assert cache in js, cache  # the panels fill the tile cache too


def test_motion_uses_transform_and_opacity_only_and_respects_reduced_motion_and_night():
    css = _read("style.css")
    for value in re.findall(r"transition:\s*([^;}]+)", css):
        for part in re.sub(r"\([^)]*\)", "", value).split(","):  # cubic-bezier(...) has commas
            prop = part.strip().split()[0]
            assert prop in {"transform", "opacity", "none"}, value
    for name, body in re.findall(r"@keyframes\s+([\w-]+)\s*\{(.*?\})\s*\}", css, re.S):
        props = set(re.findall(r"([a-z-]+)\s*:", body))
        assert props <= {"transform", "opacity"}, (name, props)
    assert "@media (prefers-reduced-motion: reduce)" in css
    for rule in ("body.night #drawer.grow", "body.night #tile-timer.ringing .wv", "body.night #idle.waking"):
        assert rule in css, rule
    for anim in (
        "@keyframes grow",
        "@keyframes shrink",
        "@keyframes wv",
        "#idle.waking #idle-time",
        ".lp .hl",
    ):
        assert anim in css, anim
    js = _read("app.js")
    assert "function setNight(on)" in js and "setNight(false);" in js
    assert 'matchMedia("(prefers-reduced-motion: reduce)")' in js  # panels and wake skip their delays then


def test_touch_targets_and_no_hover_only_controls():
    css = _read("style.css")
    assert ":hover" not in css
    assert "min-height: 56px; min-width: 56px" in css  # every button
    assert re.search(r"#drawer \.close \{[^}]*min-height: 64px", css)


def test_no_inline_code_navigation_or_new_files():
    html, js = _read("index.html"), _read("app.js")
    assert not re.search(r"<script(?![^>]*\bsrc=)|\sstyle=|\son[a-z]+=|<a\s", html)
    assert not re.search(r"location\.(assign|replace|href)|history\.|window\.open", js)
    assert set(ASSETS) == {
        "wakehook.js",
        "index.html",
        "app.js",
        "orb.js",
        "keyboard.js",
        "idle.js",
        "sky.js",
        "skydata.js",
        "scene.js",
        "tiles.js",
        "orbgl.js",
        "room.js",
        "phones.js",
        "glide.js",
        "idle.css",
        "style.css",
        "manrope.woff2",
        "manrope-OFL.txt",
    }


def test_app_js_is_valid_syntax():
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    r = subprocess.run([node, "--check", str(WEB / "app.js")], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


def test_tile_grid_order_weather_tile_and_no_history_left():
    html, js, css = _read("index.html"), _read("app.js"), _read("style.css")
    order = re.findall(r'<button type="button" id="tile-(\w+)" class="tile"', html)
    assert order == list(PANELS)
    for needle in (
        'data-panel="history"',
        "pHistory",
        "histheard",
        "tile-history",
        "refreshHistory",
        "tileHistory",
        "exchanges(",
    ):
        assert needle not in html + js + css.replace("history.", ""), needle
    assert "async function loadHistory()" in js and "setHeard(" in js
    for i in (
        "tile-weather-icon",
        "tile-weather-big",
        "tile-weather-min",
        "tile-weather-pct",
    ):
        assert f'id="{i}"' in html, i
    assert "<svg" in html and "http" not in _section(html, 'id="tile-weather"', 'id="tile-shopping"')
    assert "weather: pWeather" in js and '$("tile-weather").hidden = !w' in js
    assert (
        "@media (prefers-reduced-motion: reduce)" in css and "*, *::before, *::after { animation: none" in css
    )


def test_today_tile_has_no_weather_and_panel_no_departures():
    js = _read("app.js")
    tile = js.split("// Today: the next departure", 1)[1].split("// Weather:", 1)[0]
    assert "glance.weather" not in tile and "visibleDeps()" in tile
    panel = js.split("async function pToday(body)", 1)[1].split("// weather panel", 1)[0]
    assert "departures" not in panel and "weather" not in panel and "slice(0, 7)" in panel


def test_departure_filter_and_switch_are_persisted_and_applied_everywhere():
    html, js = _read("index.html"), _read("app.js")
    for i in ("set-deps", "set-lines", "set-lines-reset"):
        assert f'id="{i}"' in html, i
    for key in ("jarvis.kiosk.deps", "jarvis.kiosk.lines", "jarvis.kiosk.lines.hidden"):
        assert f'"{key}"' in js, key
    idle = js.split("function renderIdle()", 1)[1].split("shiftIdle();", 1)[0]
    assert "visibleDeps()" in idle  # the idle clock obeys the switch and the filter too
    assert "noteLines()" in js and "function visibleDeps()" in js
