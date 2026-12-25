"""Kiosk web shell, glance and voice upload (allow-list stays deny-by-default: see test_kiosk.py)."""

import re
import secrets
from pathlib import Path

import httpx
from fakes import FakeAgent
from fastapi import FastAPI
from test_app_api import running
from test_kiosk import clock, make_app, make_router, pair, parts  # noqa: F401  (fixtures)

from personal_claude_assistant.app_api.api import PREFIX
from personal_claude_assistant.app_api.devices import ROLE_KIOSK
from personal_claude_assistant.app_api.kiosk_routes import KIOSK_ROUTES
from personal_claude_assistant.core.kiosk import KIOSK_PROMPT, kiosk_chat_id, kiosk_prompt, set_kiosk_lang


class StubMedia:
    """Stands in for MediaProcessor: every audio attachment 'says' the same words."""

    seen: list = []

    async def transcribe(self, attachments):
        from personal_claude_assistant.media.processor import VoiceResult

        self.seen.extend(a.lang for a in attachments)

        return VoiceResult(transcripts=["turn on the lamp"], rest=[])


def web_client():
    from personal_claude_assistant.kiosk.web import kiosk_web_router

    app = FastAPI()
    app.include_router(kiosk_web_router())
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")


async def test_kiosk_page_is_served_with_strict_csp():
    async with web_client() as c:
        for path, kind in (
            ("/kiosk", "text/html"),
            ("/kiosk/app.js", "javascript"),
            ("/kiosk/style.css", "css"),
        ):
            r = await c.get(path)
            assert r.status_code == 200 and kind in r.headers["content-type"], path
            csp = r.headers["content-security-policy"]
            assert "default-src 'none'" in csp and "script-src 'self'" in csp and "unsafe" not in csp
            assert r.headers["x-content-type-options"] == "nosniff"


async def test_kiosk_static_serving_refuses_traversal_and_unknown_files():
    async with web_client() as c:
        for path in (
            "/kiosk/..%2f..%2fconfig.yaml",
            "/kiosk/%2e%2e/web.py",
            "/kiosk/../web.py",
            "/kiosk/..%5cweb.py",
            "/kiosk/web.py",
            "/kiosk/__init__.py",
            "/kiosk/index.html/x",
            "/kiosk/%00app.js",
        ):
            assert (await c.get(path)).status_code == 404, path


def test_kiosk_shell_has_no_external_requests():
    from personal_claude_assistant.kiosk.web import ASSETS, WEB

    for name in ASSETS:
        if name.startswith("manrope"):  # the font and its licence text (a file, never linked)
            continue
        text = (WEB / name).read_text()
        assert not re.search(r"(https?:)?//[a-z0-9.-]+\.[a-z]{2,}", text, re.I), name
        assert "@import" not in text
    assert {p.name for p in WEB.iterdir()} == set(ASSETS)  # nothing unlisted ships


def test_kiosk_assets_have_no_inline_code_or_external_hosts():
    from personal_claude_assistant.kiosk.web import ASSETS, WEB

    html = (WEB / "index.html").read_text()
    assert not re.search(r"<script(?![^>]*\bsrc=)", html)  # no inline script
    assert not re.search(r"\sstyle=|\son[a-z]+=", html)  # no inline style or handlers (strict CSP)
    for name in ASSETS:
        if name.startswith("manrope"):
            continue
        text = (WEB / name).read_text()
        assert not re.search(
            r"https?:|wss?:|//cdn|fonts\.googleapis|\beval\(|new Function|document\.write", text
        ), name
        assert "innerHTML" not in text, name  # text is always set as textContent


def test_kiosk_js_only_uses_ids_that_exist_in_the_page():
    from personal_claude_assistant.kiosk.web import WEB

    html = (WEB / "index.html").read_text()
    js = (WEB / "app.js").read_text()
    ids = set(re.findall(r'id="([^"]+)"', html))
    used = set(re.findall(r'\$\("([^"]+)"\)', js))
    assert used - ids == {"timer-count"}  # created at runtime by the timer panel


def test_kiosk_js_is_valid_syntax():
    import shutil
    import subprocess

    import pytest

    from personal_claude_assistant.kiosk.web import WEB

    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    r = subprocess.run([node, "--check", str(WEB / "app.js")], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


def test_kiosk_new_routes_are_on_the_allow_list():
    assert ("POST", "/upload") in KIOSK_ROUTES and ("GET", "/kiosk/glance") in KIOSK_ROUTES
    assert ("GET", "/files/{file_id}") not in KIOSK_ROUTES  # signed URLs carry their own check


async def test_kiosk_glance_is_time_only_without_sources(parts, clock, tmp_path):  # noqa: F811
    ch, devices = parts
    kiosk_auth, _, _ = pair(devices, "Deck", ROLE_KIOSK)
    _, client = make_app(ch, devices, clock, tmp_path)
    async with client:
        r = await client.get(f"{PREFIX}/kiosk/glance?lang=de", headers=kiosk_auth)
        assert r.status_code == 200
        body = r.json()
        assert set(body) == {"time", "timezone", "lang", "weather", "hourly", "departures", "sun"}
        assert body["lang"] == "de" and body["weather"] is None and body["departures"] is None


async def test_glance_only_exposes_whitelisted_fields():
    from datetime import UTC, datetime

    from personal_claude_assistant.kiosk.glance import KioskGlance
    from personal_claude_assistant.transit.client import Departure

    async def weather():
        return {
            "city": "Placeville",
            "min": 3.2,
            "max": 9,
            "rain_pct": 40,
            "sky": "cloudy",
            "calendar": ["x"],
        }

    async def departures():
        d = Departure(datetime(2026, 1, 1, 8, 5, tzinfo=UTC), None, "U1", "Central", "2", 3, False)
        return "Home Stop", [d]

    out = await KioskGlance("UTC", weather, departures)("en")
    assert set(out) == {"time", "timezone", "lang", "weather", "hourly", "departures", "sun"}
    assert set(out["weather"]) == {"min", "max", "rain_pct", "sky", "summary"}
    assert "Placeville" not in str(out) and "calendar" not in str(out)
    assert out["departures"] == {
        "stop": "Home Stop",
        "items": [
            {"time": "08:05", "line": "U1", "direction": "Central", "delay_min": 3, "cancelled": False}
        ],
    }
    assert "Regen" in (await KioskGlance("UTC", weather)("de"))["weather"]["summary"]

    async def boom():
        raise RuntimeError("down")

    broken = await KioskGlance("UTC", boom, boom)("en")
    assert broken["weather"] is None and broken["departures"] is None


async def test_glance_hourly_is_whitelisted_next_eight_hours_and_departures_capped_at_twelve():
    from datetime import UTC, datetime

    from personal_claude_assistant.kiosk.glance import MAX_DEPARTURES, KioskGlance
    from personal_claude_assistant.transit.client import Departure

    async def hourly():
        return [{"h": h, "temp": 10.4 + h, "rain": h, "wind": 9, "secret": 1} for h in range(24)]

    async def departures():
        d = Departure(datetime(2026, 1, 1, 8, 5, tzinfo=UTC), None, "S11", "Central", "2", 0, False)
        return "Central Station", [d] * 20

    now = lambda: datetime(2026, 1, 1, 14, 30, tzinfo=UTC)  # noqa: E731
    out = await KioskGlance("UTC", departures=departures, hourly=hourly, now=now)("en")
    assert MAX_DEPARTURES == 12 and len(out["departures"]["items"]) == 12
    assert [x["time"] for x in out["hourly"]] == [f"{h}:00" for h in range(14, 22)]
    assert out["hourly"][0] == {"time": "14:00", "temp": 24, "rain_pct": 14}
    assert "wind" not in str(out["hourly"]) and "secret" not in str(out["hourly"])
    assert (await KioskGlance("UTC", now=now)("en"))["hourly"] is None


async def test_kiosk_voice_upload_goes_to_its_own_chat_and_is_transcribed(parts, clock, tmp_path):  # noqa: F811
    ch, devices = parts
    kiosk_auth, _, kdev = pair(devices, "Deck", ROLE_KIOSK)
    owner_auth, _, _ = pair(devices, "Phone")
    agent = FakeAgent()
    router = make_router(ch, agent)
    router.media = StubMedia()
    _, client = make_app(ch, devices, clock, tmp_path)
    async with client, running(ch, router.handle):
        files = {"file": ("v.ogg", b"OggS", "audio/ogg")}
        r = await client.post(f"{PREFIX}/upload", headers=kiosk_auth, files=files, data={"lang": "de"})
        assert r.status_code == 200
        await ch.drain()
        assert StubMedia.seen == ["de"]
        session = f"app:{kiosk_chat_id(kdev.id)}"
        assert agent.prompts == [(session, "turn on the lamp")]
        assert "Deutsch" in kiosk_prompt(session)
        k_hist = (await client.get(f"{PREFIX}/messages", headers=kiosk_auth)).json()["messages"]
        o_hist = (await client.get(f"{PREFIX}/messages", headers=owner_auth)).json()["messages"]
        assert k_hist and not any("lamp" in m["text"] for m in o_hist)
        doc = {"file": ("a.pdf", b"%PDF", "application/pdf")}
        assert (await client.post(f"{PREFIX}/upload", headers=kiosk_auth, files=doc)).status_code == 415
        two = [("file", ("a.ogg", b"1", "audio/ogg")), ("file", ("b.ogg", b"2", "audio/ogg"))]
        assert (await client.post(f"{PREFIX}/upload", headers=kiosk_auth, files=two)).status_code == 415


def test_kiosk_prompt_follows_language_and_stays_short():
    key = "app:kiosk:" + secrets.token_hex(3)
    assert kiosk_prompt(key) == KIOSK_PROMPT
    set_kiosk_lang(key, "en")
    assert kiosk_prompt(key).endswith("English.")
    set_kiosk_lang(key, "xx")  # unknown: ignored
    assert kiosk_prompt(key).endswith("English.")
    assert len(kiosk_prompt(key)) < 1200


def test_kiosk_leave_flow_ids_strings_and_no_navigation():
    from personal_claude_assistant.kiosk.web import WEB

    html = (WEB / "index.html").read_text()
    js = (WEB / "app.js").read_text()
    ids = set(re.findall(r'id="([^"]+)"', html))
    assert {"exit-corner", "exit-ring", "leave", "leave-yes", "leave-no", "leave-msg", "idle-time"} <= ids
    for key in ("leave_title", "leave_yes", "leave_no", "leave_fail"):
        assert len(re.findall(rf"\b{key}:", js)) == 2, key  # DE and EN
    assert "window.close()" in js
    assert not re.search(
        r"location\.(assign|replace)|location(\.href)?\s*=[^=]|history\.(pushState|replaceState|go|back)",
        js,
    )


def test_kiosk_settings_panel_ids_strings_and_safety():
    from personal_claude_assistant.kiosk.web import WEB

    html = (WEB / "index.html").read_text()
    js = (WEB / "app.js").read_text()
    css = (WEB / "style.css").read_text()
    ids = set(re.findall(r'id="([^"]+)"', html))
    need = {"gear", "idle-gear", "settings", "settings-close", "set-lang", "set-sound", "set-dim", "set-fs"}
    assert need | {"set-forget", "set-about", "set-exit", "exit-msg"} <= ids
    assert html.index('id="set-exit"') > html.index('id="set-about"')  # Exit is the last control
    keys = (
        "settings set_lang set_sound set_dim set_screen fs_on fs_off fs_na forget forget_sure "
        "set_about srv_ok srv_bad exit_kiosk gear"
    ).split()
    for key in keys:
        assert len(re.findall(rf"\b{key}:", js)) == 2, key  # DE and EN
    assert "Alt+F4" in js and "Steam" in js
    assert "requestFullscreen" in js and "exitFullscreen" in js
    assert not re.search(r"<script(?![^>]*\bsrc=)[^>]*>|\son\w+=|style=", html)
    assert not re.search(r"location\.(assign|replace)|location(\.href)?\s*=[^=]|history\.", js)
    assert "min-height: 96px" in css and "width: 64px" in css


def _web_dir():
    from personal_claude_assistant.kiosk.web import WEB

    return WEB


def _web_js() -> str:
    from personal_claude_assistant.kiosk.web import WEB

    return (WEB / "app.js").read_text()


def test_kiosk_light_presets_constant():
    m = re.search(r"const LIGHT_PRESETS = \[([^\]]*)\];", _web_js())
    assert m and [int(x) for x in m.group(1).split(",")] == [0, 25, 50, 75, 100]


def test_kiosk_js_fetches_only_allowed_kiosk_routes():
    js = _web_js()
    paths = set(re.findall(r'\b(?:api|post)\(\s*"(/[a-z/]+)', js))
    allowed = {p for _, p in KIOSK_ROUTES}
    assert {"/home", "/todos", "/kiosk/glance"} <= paths
    for p in paths:
        base = p.rstrip("/")
        assert base in allowed or any(a.startswith(base + "/") for a in allowed), p
    assert re.findall(r"fetch\(([^,)]*)", js) == [
        "API + path",
        'API + "/kiosk/pair/local"',
        'API + "/pair"',
        "u",
    ]  # api(), pairing and the page-code check (pageSig) only


def test_kiosk_update_check_covers_every_served_page_file():
    from personal_claude_assistant.kiosk.web import ASSETS

    js = _web_js()
    block = re.search(r"const PAGE_FILES = \[(.*?)\];", js, re.S).group(1)
    names = {m.rsplit("/", 1)[-1] for m in re.findall(r'"(/kiosk/[a-z.]+)"', block)}
    names.add("app.js")  # SCRIPT_URL
    page = {n for n in ASSETS if not n.startswith("manrope")}  # the font never changes on its own
    assert names == page, (names, page)  # a new asset must be part of the update check


def test_kiosk_new_strings_exist_in_both_languages():
    en, de = _web_js().split("    de: {", 1)
    for key in ("scenes", "todosTitle", "overdue", "off", "on", "todosToday", "slipped"):
        assert re.search(rf"\b{key}:", en), key
        assert re.search(rf"\b{key}:", de), key


def test_kiosk_idle_block_ids_and_no_navigation():
    from personal_claude_assistant.kiosk.web import WEB

    html = (WEB / "index.html").read_text()
    for i in ("idle-block", "idle-deps", "idle-todos"):
        assert f'id="{i}"' in html
    assert not re.search(r"location\.(href|assign|replace)\s*=|window\.open|<a\s", _web_js() + html)


def test_kiosk_self_healing_pairing_reconnect_and_update():
    from personal_claude_assistant.kiosk.web import WEB

    js, html = _web_js(), (WEB / "index.html").read_text()
    assert "/kiosk/pair/local" in js and '"[::1]"' in js and "PAIR_GAP_MS = 30000" in js
    assert "jarvis.kiosk.name" in js and "toast" in html
    for const in (
        "BACKOFF_MIN_MS = 1000",
        "BACKOFF_MAX_MS = 30000",
        "STALL_MS = 90000",
        "BANNER_AFTER_MS = 8000",
        "LONG_DOWN_MS = 180000",
        "UPDATE_MS = 600000",
        'SCRIPT_URL = "/kiosk/app.js"',
    ):
        assert const in js, const
    assert 'cache: "no-store"' in js and "setInterval(checkUpdate, UPDATE_MS)" in js
    assert len(re.findall(r"location\.reload\(\)", js)) == 1
    assert not re.search(r"location\.(assign|replace)|location(\.href)?\s*=[^=]|history\.|window\.open", js)
    for key in ("reconnecting", "reconnected"):
        assert len(re.findall(rf"\b{key}:", js)) == 2, key
    assert not re.search(r"console\.\w+\([^)]*token", js)


def test_kiosk_plug_lights_in_lights_panel():
    js = _web_js()
    assert "p.light === true" in js and '"/plugs", { quiet: true }' in js
    assert "quiet: true" in js and "plugLightsAll(body, p !== 0)" in js
    assert "p === 0 || p === 100" not in js  # any level above 0 switches plug lights on


def test_kiosk_talk_is_hold_to_talk_with_pointer_events_not_a_toggle():
    js = _web_js()
    assert not re.search(r'\$\("talk"\)\.addEventListener\("click"', js)
    assert "talk-cancel" not in js and "talk-cancel" not in (_web_dir() / "index.html").read_text()
    for ev in (
        "pointerdown",
        "pointermove",
        "pointerup",
        "pointercancel",
        "lostpointercapture",
        "contextmenu",
    ):
        assert f'"{ev}"' in js, ev
    assert "setPointerCapture" in js and "ev.preventDefault()" in js
    assert 'document.addEventListener("visibilitychange"' in js and '"pagehide"' in js
    assert "PTT.CANCEL_PX" in js and "gestureAbort();" in js  # connection loss aborts too
    orb = (_web_dir() / "orb.js").read_text()
    assert "CANCEL_PX = 120" in orb and "MIN_MS = 600" in orb
    assert 'cancel: "cancel"' in orb  # the app's cancel look is mapped
    assert "Tap to send" not in js and "Tippen zum Senden" not in js


def test_kiosk_talk_labels_in_both_languages_and_touch_css():
    en, de = _web_js().split("    de: {", 1)
    for key in ("hold", "recording", "release", "sending", "offlinehold"):
        assert re.search(rf"\b{key}:", en), key
        assert re.search(rf"\b{key}:", de), key
    assert "RECORDING %s" in en and "AUFNAHME %s" in de
    assert "Hold the orb to talk" in en and "Release to cancel" in en and "SENDING" in en
    css = (_web_dir() / "style.css").read_text()
    assert "touch-action: none" in css and "user-select: none" in css and "-webkit-touch-callout: none" in css


def test_kiosk_heard_block_strings_and_markup():
    html = (_web_dir() / "index.html").read_text()
    js = _web_js()
    for i in ("heard", "heard-label", "you"):
        assert f'id="{i}"' in html
    assert (
        'data-panel="history"' not in html
        and "history" not in js.split("    de: {", 1)[0].split("en: {", 1)[1]
    )
    en, de = js.split("    de: {", 1)
    for key in (
        "iheard",
        "transcribing",
        "nounderstand",
        "sendfail",
    ):
        assert re.search(rf"\b{key}:", en), key
        assert re.search(rf"\b{key}:", de), key
    assert "I heard" in en and "Ich habe verstanden" in de
    assert "Transcribing..." in en and "Ich höre nach..." in de
    assert "I could not understand that, please try again" in en
    assert "Could not send, please try again" in en
    assert '"/messages?limit=10"' in js and "async function loadHistory()" in js
    css = (_web_dir() / "style.css").read_text()
    assert "-webkit-line-clamp: 3" in css and ".heard.transcribing" in css
    assert not re.search(
        r"location\.(href|assign|replace)\s*=|window\.open|<a\s|\sstyle=|\sonclick=", js + html
    )


def test_kiosk_transcribing_state_has_a_timeout_guard():
    """The server drops a voice message with an empty/failed transcript without any event: the page must not
    stay on 'Transcribing...' forever."""
    js = _web_js()
    m = re.search(r"const TRANSCRIBE_GUARD_MS = (\d+);", js)
    assert m and 20000 <= int(m.group(1)) <= 120000
    assert "guardId !== transcribeGuard" in js  # a newer recording cancels an older wait
    guard = js.split("const guardId = ++transcribeGuard;", 1)[1].split("const fd = new FormData", 1)[0]
    assert 'setHeard("fail")' in guard and "busy = false" in guard and "sending = false" in guard


def test_kiosk_reads_the_voice_transcript_echo_the_router_sends():
    """The server echoes a voice message's transcript as an assistant message `🎙️ "text"` (core/router.py); the
    page shows it as 'I heard' and must not treat the empty voice note itself as a failure."""
    import json
    import shutil
    import subprocess
    from pathlib import Path

    from personal_claude_assistant.core import router

    assert "f'🎙️ \"{t}\"'" in Path(router.__file__).read_text(encoding="utf-8")  # the format the page parses
    js = _web_js()
    m = re.search(r"const VOICE_ECHO = (/.*?/u);", js)
    assert m, "VOICE_ECHO missing"
    assert (
        'setHeard("fail")' in js.split("function render(m)", 1)[1].split("async function loadHistory", 1)[0]
    )
    # the empty user message of a voice note must not fail on its own
    render = js.split("function render(m)", 1)[1].split("async function loadHistory", 1)[0]
    user_branch = render.split('m.role === "user"', 1)[1].split("} else if (echo !== null)", 1)[0]
    assert 'setHeard("fail")' not in user_branch
    node = shutil.which("node")
    if node is None:
        return
    cases = [
        '🎙️ "What is 2 plus 2?"',
        '🎙 "no selector"',
        '🎙️ "two\nlines"',
        "2 plus 2 is 4.",
        '"just quotes"',
        "",
    ]
    script = (
        f"const re = {m.group(1)};"
        f" const cases = {json.dumps(cases)};"
        " console.log(JSON.stringify(cases.map(s => { const x = re.exec(s); return x ? x[1] : null; })));"
    )
    out = subprocess.run([node, "-e", script], capture_output=True, text=True, check=True).stdout
    assert json.loads(out) == ["What is 2 plus 2?", "no selector", "two\nlines", None, None, None]


def test_kiosk_silent_recording_is_answered_at_once_without_an_upload():
    """A recording that never rose above speech level is not uploaded: the page says so immediately."""
    js = _web_js()
    lvl = re.search(r"const VOICE_LEVEL = ([0-9.]+);", js)
    frames = re.search(r"const MIN_VOICED_FRAMES = (\d+);", js)
    assert lvl and 0.02 <= float(lvl.group(1)) <= 0.2
    assert frames and 3 <= int(frames.group(1)) <= 30
    finish = js.split("async function finishRecording", 1)[1].split("const base", 1)[0]
    gate = finish.split("r.metered && r.voiced < MIN_VOICED_FRAMES", 1)[1]
    assert 'setHeard("silent")' in gate and "return;" in gate  # before the blob and the upload exist
    assert "r.voiced++" in js and "r.metered = true" in js
    # a failed meter must not block talking: only a measured silence is dropped
    assert "r.metered &&" in finish
    en, de = js.split("    de: {", 1)
    assert re.search(r"\bsilent:", en) and re.search(r"\bsilent:", de)
    css = (
        Path(__file__).resolve().parents[1] / "src/personal_claude_assistant/kiosk/web/style.css"
    ).read_text()
    assert ".heard.silent" in css


def test_kiosk_heard_block_fades_after_five_seconds_and_is_not_restored():
    js = _web_js()
    assert re.search(r"const HEARD_SHOW_MS = 5000;", js)
    body = js.split("function setHeard(mode, text) {", 1)[1].split("function renderHeard", 1)[0]
    assert "clearTimeout(heardTimer)" in body and "HEARD_SHOW_MS" in body
    assert 'mode !== "transcribing"' in body  # the wait for a transcript is not on a timer
    assert 'setHeard("none")' in body
    load = js.split("async function loadHistory()", 1)[1].split("connection state shared", 1)[0]
    assert "setHeard(" not in load  # an old request is not shown again after a reload


def test_kiosk_heard_fade_is_not_restarted_by_a_redraw_of_an_old_message():
    """render() runs again for a seen message (stream replay): only a NEW one may restart the fade."""
    js = _web_js()
    render = js.split("function render(m) {", 1)[1].split("async function loadHistory", 1)[0]
    assert '!had && hasWords(m.text)) setHeard("text", m.text)' in render
    assert 'if (hasWords(echo)) { if (!had) setHeard("text", echo); }' in render


def test_kiosk_todos_use_the_server_selection_and_idle_shows_only_a_count():
    js = _web_js()
    assert "todoInfo" in js and "slipped_items" in js  # the filtered feed + the collapsed Slipped section
    assert "pickTodos(todos, 5)" not in js  # no to-do texts on the idle screen
    assert re.search(r'fillLines\(\$\("idle-todos"\), extras && todoInfo\.today', js)
    assert "row todo" in js  # long titles wrap in the panel
