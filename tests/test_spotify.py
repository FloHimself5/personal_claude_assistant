# ruff: noqa: E501
"""Spotify: PKCE, token refresh, name resolution, devices, 429, tools, /music, API routes, feature off."""

import asyncio
import json
import stat
from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from fastapi import FastAPI

from personal_claude_assistant.app_api.api import app_api_router
from personal_claude_assistant.app_api.devices import DeviceStore
from personal_claude_assistant.channels.app_ch import AppChannel
from personal_claude_assistant.channels.app_log import AppLog
from personal_claude_assistant.config import SpotifyAfterBriefing, SpotifyConfig
from personal_claude_assistant.core.feature import FeatureContext
from personal_claude_assistant.spotify.auth import AuthError, SpotifyAuth, challenge_for, make_verifier
from personal_claude_assistant.spotify.client import SpotifyClient, SpotifyError
from personal_claude_assistant.spotify.feature import SpotifyFeature
from personal_claude_assistant.spotify.service import SpotifyService, parse_link
from personal_claude_assistant.spotify.tools import create_music_server, guarded

PLAYLISTS = [
    {"name": "Deep Focus Mix", "uri": "spotify:playlist:p1", "id": "p1"},
    {"name": "Party", "uri": "spotify:playlist:p2", "id": "p2"},
]
DEVICES = [
    {"id": "d1", "name": "Kitchen Speaker", "type": "Speaker", "is_active": False, "volume_percent": 30},
    {"id": "d2", "name": "MacBook", "type": "Computer", "is_active": True, "volume_percent": 50},
]
TRACK = {"name": "Song", "uri": "spotify:track:t1", "artists": [{"name": "Band"}], "type": "track"}


class Fake:
    """Routes httpx requests to canned answers; records (method, path, params, body)."""

    def __init__(self) -> None:
        self.calls: list[tuple] = []
        self.search: dict = {}
        self.replies: list[httpx.Response] = []  # consumed first, any path

    def __call__(self, req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content) if req.content and req.url.host != "accounts.spotify.com" else None
        if req.url.host == "accounts.spotify.com":
            self.calls.append(("TOKEN", dict(parse_qs(req.content.decode()))))
            body = {"access_token": "AT2", "expires_in": 3600}
            if b"authorization_code" in req.content:
                body["refresh_token"] = "RT2"
            return httpx.Response(200, json=body)
        path = req.url.path.removeprefix("/v1")
        self.calls.append((req.method, path, dict(req.url.params), body))
        if self.replies:
            return self.replies.pop(0)
        if path == "/me/playlists" and req.method == "GET":
            return httpx.Response(200, json={"items": PLAYLISTS, "next": None})
        if path == "/me/player/devices":
            return httpx.Response(200, json={"devices": DEVICES})
        if path == "/search":
            return httpx.Response(200, json=self.search)
        if path == "/me/player":
            return httpx.Response(
                200,
                json={
                    "is_playing": True,
                    "shuffle_state": False,
                    "device": DEVICES[1],
                    "item": {**TRACK, "album": {"name": "LP", "images": []}, "duration_ms": 1000},
                },
            )
        if path == "/me/player/currently-playing":
            return httpx.Response(200, json={"item": TRACK})
        if path == "/me/playlists":
            return httpx.Response(201, json={"id": "new", "uri": "spotify:playlist:new"})
        if path == "/me/top/artists":
            return httpx.Response(200, json={"items": [{"name": "Band"}]})
        if path == "/me/top/tracks":
            return httpx.Response(200, json={"items": [TRACK]})
        if path == "/me":
            return httpx.Response(200, json={"product": "premium"})
        return httpx.Response(204)


def token_file(tmp_path, expires=10**10):
    p = tmp_path / "spotify_token.json"
    p.write_text(json.dumps({"access_token": "AT", "refresh_token": "RT", "expires_at": expires}))
    return p


def make(tmp_path, cfg=None, **kw):
    fake = Fake()
    tr = httpx.MockTransport(fake)
    cfg = cfg or SpotifyConfig(enabled=True, client_id="cid", **kw)
    auth = SpotifyAuth("cid", cfg.redirect_uri, token_file(tmp_path), tr)
    slept = []

    async def sleep(s):
        slept.append(s)

    svc = SpotifyService(cfg, auth, SpotifyClient(auth, tr, sleep))
    return svc, fake, slept


# -- auth ------------------------------------------------------------------------------------
def test_pkce_challenge_matches_rfc_vector():
    # RFC 7636 appendix B
    assert (
        challenge_for("dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk")
        == "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM"
    )
    v = make_verifier()
    assert 43 <= len(v) <= 128


async def test_login_url_and_code_exchange(tmp_path):
    fake = Fake()
    a = SpotifyAuth(
        "cid", "http://127.0.0.1:8787/spotify/callback", tmp_path / "t.json", httpx.MockTransport(fake)
    )
    q = parse_qs(urlparse(a.login_url()).query)
    assert q["code_challenge_method"] == ["S256"] and q["client_id"] == ["cid"]
    assert "user-read-playback-state" in q["scope"][0]
    state = q["state"][0]
    with pytest.raises(AuthError):
        await a.complete("c", "bogus")
    await a.complete("CODE", state)
    sent = fake.calls[0][1]
    assert sent["grant_type"] == ["authorization_code"] and sent["code"] == ["CODE"]
    assert challenge_for(sent["code_verifier"][0]) == q["code_challenge"][0]
    assert a.logged_in and stat.S_IMODE((tmp_path / "t.json").stat().st_mode) == 0o600
    with pytest.raises(AuthError):  # state is single-use
        await a.complete("CODE", state)


async def test_login_needs_client_id(tmp_path):
    with pytest.raises(AuthError):
        SpotifyAuth(None, "x", tmp_path / "t").login_url()


async def test_expired_token_refreshes_and_keeps_refresh_token(tmp_path):
    fake = Fake()
    p = token_file(tmp_path, expires=0)
    a = SpotifyAuth("cid", "x", p, httpx.MockTransport(fake), clock=lambda: 1000.0)
    assert await a.access_token() == "AT2"
    assert fake.calls[0][1]["grant_type"] == ["refresh_token"]
    assert json.loads(p.read_text())["refresh_token"] == "RT"
    assert await a.access_token() == "AT2" and len(fake.calls) == 1  # cached now


async def test_requests_at_the_same_moment_refresh_the_token_once(tmp_path):
    """The refresh token changes with each use: two refreshes with the same one can end the login."""
    import asyncio

    spent: list[str] = []

    async def token_server(req: httpx.Request) -> httpx.Response:
        spent.append(parse_qs(req.content.decode())["refresh_token"][0])
        await asyncio.sleep(0.01)  # the answer takes a moment, so the callers overlap
        n = len(spent)
        body = {"access_token": f"AT{n}", "refresh_token": f"RT{n}", "expires_in": 3600}
        return httpx.Response(200, json=body)

    p = token_file(tmp_path, expires=0)
    a = SpotifyAuth("cid", "x", p, httpx.MockTransport(token_server), clock=lambda: 1000.0)
    assert await asyncio.gather(*(a.access_token() for _ in range(4))) == ["AT1"] * 4
    assert spent == ["RT"] and json.loads(p.read_text())["refresh_token"] == "RT1"
    # the next expiry is again one refresh, with the newest refresh token
    a._save({"access_token": "old", "refresh_token": "RT1", "expires_at": 0})
    first, second = asyncio.ensure_future(a.access_token()), asyncio.ensure_future(a.access_token())
    await asyncio.sleep(0)
    await a._refresh_lock.acquire()  # queue behind both, then let them run
    a._refresh_lock.release()
    assert spent == ["RT", "RT1"] and {first.result(), second.result()} == {"AT2"}


async def test_not_logged_in(tmp_path):
    with pytest.raises(AuthError):
        await SpotifyAuth("cid", "x", tmp_path / "none.json").access_token()


# -- client ----------------------------------------------------------------------------------
async def test_429_retry_after_then_success(tmp_path):
    svc, fake, slept = make(tmp_path)
    fake.replies = [httpx.Response(429, headers={"Retry-After": "2"}, json={})]
    assert len(await svc.client.devices()) == 2
    assert slept == [2.0]


async def test_429_gives_up_and_errors_are_friendly(tmp_path):
    svc, fake, slept = make(tmp_path)
    fake.replies = [
        httpx.Response(429, headers={"Retry-After": "1"}, json={"error": {"message": "slow"}})
    ] * 3
    with pytest.raises(SpotifyError) as e:
        await svc.client.devices()
    assert e.value.status == 429 and "rate limiting" in e.value.friendly()
    fake.replies = [
        httpx.Response(403, json={"error": {"status": 403, "reason": "PREMIUM_REQUIRED", "message": "x"}})
    ]
    out = await guarded(svc.now_text)
    assert "Premium" in out["content"][0]["text"]


# -- resolution --------------------------------------------------------------------------------
def test_parse_link():
    assert parse_link("https://open.spotify.com/playlist/abc123?si=x") == (
        "playlist",
        "spotify:playlist:abc123",
    )
    assert parse_link("hello") is None


async def test_user_playlist_beats_search(tmp_path):
    svc, fake, _ = make(tmp_path)
    uri, label, is_track = await svc.resolve("my focus playlist")
    assert uri == "spotify:playlist:p1" and not is_track and "Deep Focus" in label
    assert not any(c[1] == "/search" for c in fake.calls)


async def test_config_alias(tmp_path):
    svc, _, _ = make(tmp_path, playlists={"gym": "Party"})
    assert (await svc.resolve("gym"))[0] == "spotify:playlist:p2"


async def test_falls_back_to_search_exact_then_first(tmp_path):
    svc, fake, _ = make(tmp_path)
    fake.search = {
        "tracks": {"items": [TRACK]},
        "artists": {"items": [{"name": "Radiohead", "uri": "spotify:artist:r"}]},
    }
    assert (await svc.resolve("radiohead"))[0] == "spotify:artist:r"  # exact name wins over first track
    assert (await svc.resolve("something else"))[:1] == ("spotify:track:t1",)
    fake.search = {}
    with pytest.raises(ValueError):
        await svc.resolve("zzz")


# -- devices / play ------------------------------------------------------------------------------
async def test_device_selection(tmp_path):
    svc, _, _ = make(tmp_path, default_device="Kitchen")
    assert (await svc.pick_device())["id"] == "d1"  # configured default
    assert (await svc.pick_device("macbook"))["id"] == "d2"  # by name, case-insensitive
    with pytest.raises(ValueError, match="No Spotify device"):
        await svc.pick_device("garage")
    svc2, _, _ = make(tmp_path)
    assert (await svc2.pick_device())["id"] == "d2"  # the active one


async def test_play_playlist_on_device_and_resume(tmp_path):
    svc, fake, _ = make(tmp_path)
    assert "Deep Focus" in await svc.play("focus", device="kitchen")
    m, path, params, body = fake.calls[-1]
    assert (m, path, params["device_id"], body) == (
        "PUT",
        "/me/player/play",
        "d1",
        {"context_uri": "spotify:playlist:p1"},
    )
    await svc.play()
    assert fake.calls[-1][3] is None


async def test_control_volume_relative_and_errors(tmp_path):
    svc, fake, _ = make(tmp_path)
    assert await svc.control("volume", "+10") == "Volume 60%."
    assert fake.calls[-1][2]["volume_percent"] == "60"
    assert await svc.control("shuffle", "off") == "Shuffle off."
    with pytest.raises(ValueError):
        await svc.control("volume", "loud")
    with pytest.raises(ValueError):
        await svc.control("explode")


async def test_save_playlist_create_stats(tmp_path):
    svc, fake, _ = make(tmp_path)
    assert "Saved Song - Band" in await svc.save()
    assert fake.calls[-1][:2] == ("PUT", "/me/library")
    assert "Added Song - Band to Party" in await svc.save("current", "party")
    assert fake.calls[-1][:2] == ("POST", "/playlists/p2/items")
    fake.search = {"tracks": {"items": [TRACK]}}
    assert "with 1 track" in await svc.create_playlist("Mix", "query", "song")
    created = [c for c in fake.calls if c[:2] == ("POST", "/me/playlists")][0]
    assert created[3]["public"] is False
    assert "Top artists" in await svc.stats("6months")
    assert "Band" in await svc.now_text() and (await svc.now())["device"] == "MacBook"


# -- tools -----------------------------------------------------------------------------------
async def test_tool_server_names_and_guard(tmp_path):
    svc, _, _ = make(tmp_path)
    server, names = create_music_server(svc)
    assert server is not None and len(names) == 8 and "mcp__music__music_play" in names
    out = await guarded(lambda: svc.control("nope"))
    assert out["content"][0]["text"].startswith("action must be")


# -- feature: command, api, callback, off -----------------------------------------------------
def built(tmp_path, **cfgkw):
    f = SpotifyFeature()
    f.transport = httpx.MockTransport(Fake())
    cfg = SpotifyConfig(enabled=True, client_id="cid", **cfgkw)
    f.build(FeatureContext(None, {}, tmp_path), cfg)
    return f


async def test_music_command(tmp_path):
    f = built(tmp_path)
    cmd = f.commands()["music"]
    assert "not logged in" in await cmd(None, "")
    assert "authorize?" in await cmd(None, "login")
    token_file(tmp_path)
    assert (await cmd(None, "")).startswith("Playing: Song - Band")
    assert "Deep Focus" in await cmd(None, "play focus")
    assert await cmd(None, "pause") == "Paused."
    assert "Kitchen Speaker" in await cmd(None, "devices")
    assert (await cmd(None, "bogus")).startswith("/music")


async def test_callback_route_and_api(tmp_path):
    f = built(tmp_path)
    app = FastAPI()
    f.dashboard_routes(app)
    log = AppLog(tmp_path / "app.db", keep_events=20)
    ch, devices = AppChannel(log, "42"), DeviceStore(tmp_path / "app.db")
    app.include_router(app_api_router(ch, devices, version="t", extra_routes=[f.api_routes]))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        assert (await c.get("/spotify/callback?code=x&state=bad")).status_code == 400
        assert (await c.get("/spotify/callback?error=access_denied")).status_code == 400
        state = parse_qs(urlparse(f.svc.auth.login_url()).query)["state"][0]
        assert (await c.get(f"/spotify/callback?code=x&state={state}")).status_code == 200
        assert f.svc.logged_in
        assert (await c.get("/api/v1/music/now")).status_code in (401, 422)  # device auth
        code, _ = devices.new_code("42")
        token, _ = devices.redeem(code, "Pixel")
        auth = {"Authorization": f"Bearer {token}"}
        r = await c.get("/api/v1/music/now", headers=auth)
        assert r.json()["logged_in"] is True  # the callback stored a token
        token_file(tmp_path)
        r = await c.post("/api/v1/music/control", json={"action": "pause"}, headers=auth)
        assert r.json() == {"ok": True, "message": "Paused."}
        assert (await c.post("/api/v1/music/control", json={}, headers=auth)).status_code == 400
    log.close()
    devices.close()


def test_off_registers_nothing_and_is_registered():
    from personal_claude_assistant.config import Settings
    from personal_claude_assistant.core.features_registry import BUILTIN, feature_config

    assert "spotify.feature:SpotifyFeature" in BUILTIN
    f = SpotifyFeature()
    assert f.enabled(SpotifyConfig()) is False
    assert f.mcp_servers() == {} and f.commands() != {}  # nothing built: tools absent
    assert feature_config(SimpleNamespace(spotify=SpotifyConfig()), f).enabled is False
    assert Settings.model_fields["spotify"]


# -- briefing autoplay ---------------------------------------------------------------------------
async def test_autoplay_once_per_day_with_french_playlist(tmp_path):
    f = built(
        tmp_path,
        after_briefing=SpotifyAfterBriefing(playlist="Party", device="kitchen", volume=25),
        french_days_playlist="focus",
    )
    f.autoplay_delay = 0
    f.learning = SimpleNamespace(french_day=lambda: True)
    token_file(tmp_path)
    calls = []
    f.svc.client.volume = lambda p, d=None: _rec(calls, ("vol", p, d))
    f.svc.play = lambda q, k="auto", d=None: _rec(calls, ("play", q, k, d))
    col = f.collectors()["spotify_autoplay"]
    ctx = SimpleNamespace(now=__import__("datetime").datetime(2026, 1, 5, 7, 0))
    assert await col(ctx, "briefing") is None
    assert await col(ctx, "briefing") is None  # second run the same day: nothing
    await asyncio.gather(*f._tasks)
    assert calls == [("vol", 25, "d1"), ("play", "focus", "playlist", "kitchen")]


async def _rec(calls, item):
    calls.append(item)
    return ""


# -- doctor ------------------------------------------------------------------------------------
async def test_doctor_check(tmp_path):
    f = built(tmp_path)
    check = f.doctor_checks()["Spotify"]
    assert (await check()).ok is False  # not logged in
    token_file(tmp_path)
    r = await check()
    assert r.ok and "Premium" in r.detail


# -- phone as device ---------------------------------------------------------------------------
PHONE = {"id": "ph", "name": "SM-S918B", "type": "Smartphone", "is_active": False, "volume_percent": 40}


def phone_svc(tmp_path, posted, remembered=True, **kw):
    svc, fake, slept = make(tmp_path, **kw)
    svc.store = tmp_path / "spotify_devices.json"
    if remembered:
        svc.store.write_text(json.dumps([{"name": "SM-S918B", "type": "Smartphone", "last_seen": 1}]))

    async def post(text, card):
        posted.append(card)
        return True

    view = svc.with_poster(post)
    view.sleep = svc.client.sleep  # records instead of waiting
    return view, fake, slept


async def test_phone_is_remembered_and_aliases_map(tmp_path):
    svc, fake, _ = make(tmp_path)
    svc.store = tmp_path / "spotify_devices.json"
    assert svc.is_phone("phone") and not svc.is_phone("SM-S918B")
    assert svc.is_phone("Handy") and not svc.is_phone("Kitchen")
    import personal_claude_assistant.spotify.service as mod

    DEVICES.append(PHONE)
    try:
        await svc.devices()
    finally:
        DEVICES.remove(PHONE)
    assert svc.phone_name() == "SM-S918B" and svc.is_phone("sm-s918b")
    assert json.loads(svc.store.read_text())[0]["type"] == "Smartphone"
    assert mod.norm("Handy") in mod.PHONE_ALIASES


async def test_absent_phone_emits_open_app_with_uri_then_polls_and_plays(tmp_path):
    posted: list = []
    svc, fake, slept = phone_svc(tmp_path, posted)
    polls = {"n": 0}
    orig = fake.__call__

    def route(req):
        if req.url.path.endswith("/me/player/devices"):
            polls["n"] += 1
            devs = DEVICES + ([PHONE] if polls["n"] >= 3 else [])
            fake.calls.append((req.method, "/me/player/devices", {}, None))
            return httpx.Response(200, json={"devices": devs})
        return orig(req)

    svc.client.transport = httpx.MockTransport(route)
    out = await svc.play("focus", device="phone")
    act = posted[0].data["actions"][0]
    assert (act["type"], act["app"], act["uri"]) == ("open_app", "spotify", "spotify:playlist:p1")
    assert slept == [1.0, 1.0]  # polled until it showed up
    m, path, params, body = fake.calls[-1]
    assert (path, params["device_id"], body) == (
        "/me/player/play",
        "ph",
        {"context_uri": "spotify:playlist:p1"},
    )
    assert "Opening Spotify on your phone and playing playlist Deep Focus" in out


async def test_absent_phone_gives_up_honestly_and_no_poster_without_app(tmp_path):
    posted: list = []
    svc, fake, slept = phone_svc(tmp_path, posted)
    out = await svc.play("focus", device="Handy")
    assert len(slept) == 8 and "Opening Spotify on your phone" in out
    assert not any(c[1] == "/me/player/play" for c in fake.calls)
    svc2, _, _ = phone_svc(tmp_path, [], remembered=False)
    svc2.poster = None
    assert "open Spotify on it" in await svc2.play("focus", device="phone")


async def test_transfer_to_absent_phone_opens_app(tmp_path):
    posted: list = []
    svc, fake, _ = phone_svc(tmp_path, posted)
    svc.poll_seconds = 2
    out = await svc.control("transfer", "phone")
    assert posted[0].data["actions"][0].get("uri") is None
    assert "Opening Spotify" in out


async def test_music_devices_labels_offline_phone(tmp_path):
    svc, _, _ = phone_svc(tmp_path, [])
    text = await svc.devices()
    assert "SM-S918B (Smartphone, asleep — will be woken)" in text
