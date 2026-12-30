"""Companion-app channel + /api/v1: pairing, bearer auth, chat → router → events, streaming edits, actions,
history, uploads, location delegation, rate limits, QR helpers."""

import asyncio
import base64
import json
import time
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

import httpx
import pytest
from fakes import Clock, FakeAgent
from fastapi import FastAPI

from personal_claude_assistant.app_api.api import app_api_router, event_stream, sse
from personal_claude_assistant.app_api.devices import CODE_ALPHABET, DeviceStore
from personal_claude_assistant.app_api.pairing import USAGE, app_command, pair_link
from personal_claude_assistant.channels.app_ch import AppChannel
from personal_claude_assistant.channels.app_log import AppLog
from personal_claude_assistant.core.interfaces import Card, CardButton, IncomingMessage, OutgoingMessage
from personal_claude_assistant.core.router import Router
from personal_claude_assistant.location.setup import config_link, config_payload
from personal_claude_assistant.util.qr import qr_png, qr_text

USER = "42"


class FakeLocation:
    def __init__(self) -> None:
        self.got: list = []

    async def ingest(self, msg) -> str:
        self.got.append(msg)
        return "ok"


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def parts(tmp_path, clock):
    log = AppLog(tmp_path / "app.db", keep_events=20, clock=clock)
    ch = AppChannel(log, USER, clock=clock)
    devices = DeviceStore(tmp_path / "app.db", clock=clock)
    yield ch, devices
    log.close()
    devices.close()


@asynccontextmanager
async def running(ch: AppChannel, handler):
    task = asyncio.create_task(ch.start(handler))
    await asyncio.sleep(0)
    try:
        yield
    finally:
        await ch.stop()
        await task


def make_client(ch, devices, clock, tmp_path, **kw) -> httpx.AsyncClient:
    app = FastAPI()
    kw.setdefault("inbox", tmp_path / "inbox")
    app.include_router(app_api_router(ch, devices, version="1.2", clock=clock, wall=clock, **kw))
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")


def pair(devices, name="Pixel") -> dict[str, str]:
    code, _ = devices.new_code(USER)
    token, _ = devices.redeem(code, name)
    return {"Authorization": f"Bearer {token}"}


# --- pairing -----------------------------------------------------------------------------------


async def test_pairing_one_time_and_expiry(parts, clock, tmp_path):
    ch, devices = parts
    code, expires = devices.new_code(USER)
    assert len(code) == 8 and set(code) <= set(CODE_ALPHABET) and expires == clock.t + 600
    async with make_client(ch, devices, clock, tmp_path) as c:
        r = await c.post("/api/v1/pair", json={"code": code.lower(), "device_name": "Pixel\n9"})
        assert r.status_code == 200
        body = r.json()
        assert len(body["token"]) >= 40 and body["device"]["name"] == "Pixel 9" and body["user"] == USER
        again = await c.post("/api/v1/pair", json={"code": code, "device_name": "x"})
        assert again.status_code == 401  # one-time
        late, _ = devices.new_code(USER)
        clock.t += 601
        assert (await c.post("/api/v1/pair", json={"code": late, "device_name": "x"})).status_code == 401
        assert (await c.post("/api/v1/pair", json={"code": 1})).status_code == 400
    # only the hash is stored
    raw = Path(tmp_path / "app.db").read_bytes()
    assert body["token"].encode() not in raw and code.encode() not in raw


async def test_duplicate_names_list_and_revoke(parts):
    _, devices = parts
    pair(devices, "Phone")
    pair(devices, "Phone")
    assert [d.name for d in devices.list()] == ["Phone", "Phone (2)"]
    assert devices.revoke("phone") == 1 and [d.name for d in devices.list()] == ["Phone (2)"]


async def test_app_command_pair_posts_qr_and_refuses_from_app(parts, tmp_path):
    _, devices = parts

    class Ch:
        def __init__(self):
            self.sent: list[OutgoingMessage] = []
            self.files: list[bytes] = []

        async def send(self, msg):
            self.sent.append(msg)
            self.files += [Path(f).read_bytes() for f in msg.files]
            return ["1"]

    discord = Ch()
    handle = app_command(devices, USER, "https://box.example.ts.net", {"discord": discord}, tmp_path / "tmp")
    m = IncomingMessage("discord", "c", USER, "/app pair", message_id="m")
    assert await handle(m, "pair") == ""
    out = discord.sent[0]
    assert (
        "Pairing code: **" in out.text
        and "jarvis://pair?url=https%3A%2F%2Fbox.example.ts.net&code=" in out.text
    )
    assert discord.files[0].startswith(b"\x89PNG") and not list((tmp_path / "tmp").iterdir())
    app_msg = IncomingMessage("app", USER, USER, "/app pair")
    assert "from Discord" in await handle(app_msg, "pair")
    assert "No paired devices" in await handle(m, "devices")
    assert await handle(m, "bogus") == USAGE


def test_pair_link_and_qr_helpers():
    link = pair_link("https://h.example/x", "ABCD2345")
    q = parse_qs(urlparse(link).query)
    assert link.startswith("jarvis://pair?") and q == {"url": ["https://h.example/x"], "code": ["ABCD2345"]}
    assert qr_png(link)[:8] == b"\x89PNG\r\n\x1a\n"
    text = qr_text(link)
    lines = text.splitlines()
    assert len(lines) > 10 and len({len(line) for line in lines}) == 1
    assert set(text) <= {"█", "▀", "▄", " ", "\n"}
    assert qr_text(link, invert=True) != text


def test_owntracks_config_link_payload():
    link = config_link("https://h.example/owntracks", "jarvis", "pw+/=", "phone")
    assert link.startswith("owntracks:///config?inline=")
    raw = base64.b64decode(unquote(link.split("inline=", 1)[1]))
    assert json.loads(raw) == config_payload("https://h.example/owntracks", "jarvis", "pw+/=", "phone")
    assert json.loads(raw) == {
        "_type": "configuration",
        "mode": 3,
        "url": "https://h.example/owntracks",
        "auth": True,
        "username": "jarvis",
        "password": "pw+/=",
        "deviceId": "phone",
    }


# --- auth + limits -----------------------------------------------------------------------------


async def test_bearer_good_bad_revoked(parts, clock, tmp_path):
    ch, devices = parts
    auth = pair(devices)
    async with make_client(ch, devices, clock, tmp_path) as c:
        r = await c.get("/api/v1/status", headers=auth)
        assert r.status_code == 200
        s = r.json()
        assert s["ok"] and s["version"] == "1.2" and s["user"] == USER and s["device"] == "Pixel"
        assert s["features"]["upload"] and not s["features"]["location"]
        assert (await c.get("/api/v1/status")).status_code == 401
        assert (await c.get("/api/v1/status", headers={"Authorization": "Bearer nope"})).status_code == 401
        assert (await c.get("/api/v1/status", headers={"Authorization": "Basic x"})).status_code == 401
        devices.revoke("Pixel")
        assert (await c.get("/api/v1/status", headers=auth)).status_code == 401
    assert devices.list(include_revoked=True)[0].last_seen == clock.t


async def test_status_reports_instance(parts, clock, tmp_path):
    ch, devices = parts
    auth = pair(devices)
    async with make_client(ch, devices, clock, tmp_path) as c:
        assert (await c.get("/api/v1/status", headers=auth)).json()["instance"] == {"name": "", "color": ""}
    inst = {"name": "alice", "color": "#336699", "person": "Alice"}
    async with make_client(ch, devices, clock, tmp_path, instance=inst) as c:
        assert (await c.get("/api/v1/status", headers=auth)).json()["instance"] == inst


async def test_rate_limits_device_failed_auth_and_pairing(parts, clock, tmp_path):
    ch, devices = parts
    auth = pair(devices)
    async with make_client(ch, devices, clock, tmp_path, rate_per_minute=3) as c:
        codes = [(await c.get("/api/v1/status", headers=auth)).status_code for _ in range(4)]
        assert codes == [200, 200, 200, 429]
        clock.t += 61
        assert (await c.get("/api/v1/status", headers=auth)).status_code == 200
        bad = {"Authorization": "Bearer wrong"}
        codes = [(await c.get("/api/v1/status", headers=bad)).status_code for _ in range(31)]
        assert codes[:30] == [401] * 30 and codes[30] == 429
        assert (await c.get("/api/v1/status", headers=auth)).status_code == 429  # guessing locks all out
        clock.t += 61
        assert (await c.get("/api/v1/status", headers=auth)).status_code == 200
        pairs = [
            (await c.post("/api/v1/pair", json={"code": "X", "device_name": "y"})).status_code
            for _ in range(11)
        ]
        assert pairs[:10] == [401] * 10 and pairs[10] == 429


async def test_body_caps(parts, clock, tmp_path):
    ch, devices = parts
    auth = pair(devices)
    async with make_client(ch, devices, clock, tmp_path, max_upload=100) as c, running(ch, _noop):
        r = await c.post("/api/v1/chat", headers=auth, content=b'{"text":"' + b"a" * 70000 + b'"}')
        assert r.status_code == 413
        assert (await c.post("/api/v1/chat", headers=auth, json={"text": " "})).status_code == 400
        big = await c.post("/api/v1/upload", headers=auth, files={"file": ("a.bin", b"x" * 70000)})
        assert big.status_code == 413
        mid = await c.post("/api/v1/upload", headers=auth, files={"file": ("a.bin", b"x" * 101)})
        assert mid.status_code == 413
    assert not list((tmp_path / "inbox").glob("*")) if (tmp_path / "inbox").exists() else True


async def _noop(msg):
    return None


# --- chat, events, streaming -------------------------------------------------------------------


def make_router(ch: AppChannel, agent: FakeAgent, stream: bool = False) -> Router:
    return Router(agent, {"app": ch}, {"app": {USER}}, stream_replies=stream)


async def test_chat_routes_through_router_and_events_replay(parts, clock, tmp_path):
    ch, devices = parts
    auth = pair(devices)
    agent = FakeAgent()
    router = make_router(ch, agent)
    async with make_client(ch, devices, clock, tmp_path) as c, running(ch, router.handle):
        r = await c.post("/api/v1/chat", headers=auth, json={"text": "hi", "client_msg_id": "c1"})
        assert r.status_code == 200 and r.json()["message"]["role"] == "user"
        dup = await c.post("/api/v1/chat", headers=auth, json={"text": "hi", "client_msg_id": "c1"})
        assert dup.json()["message"]["id"] == r.json()["message"]["id"]
        await ch.drain()
        assert agent.prompts == [(f"app:{USER}", "hi")]  # routed once, separate session key
        ev = (await c.get("/api/v1/events?stream=0", headers=auth)).json()
        types = [(e["type"], e["data"].get("role"), e["data"].get("text")) for e in ev["events"]]
        assert types == [("message.created", "user", "hi"), ("message.created", "assistant", "echo: hi")]
        assert ev["events"][1]["data"]["reply_to"] == r.json()["message"]["id"]
        first = ev["events"][0]["id"]
        resumed = await c.get("/api/v1/events?stream=0", headers={**auth, "Last-Event-ID": str(first)})
        assert [e["id"] for e in resumed.json()["events"]] == [ev["events"][1]["id"]]
        hist = (await c.get("/api/v1/messages?limit=1", headers=auth)).json()["messages"]
        assert [m["text"] for m in hist] == ["echo: hi"]
        older = await c.get(f"/api/v1/messages?before={hist[0]['id']}", headers=auth)
        assert [m["text"] for m in older.json()["messages"]] == ["hi"]


async def test_chat_reply_to_reaches_the_router(parts, clock, tmp_path):
    ch, devices = parts
    auth = pair(devices)
    seen: list[str | None] = []

    async def handle(msg):
        seen.append(msg.reply_to_id)

    async with make_client(ch, devices, clock, tmp_path) as c, running(ch, handle):
        ok = await c.post("/api/v1/chat", headers=auth, json={"text": "yes", "reply_to": "7"})
        assert ok.status_code == 200
        bad = await c.post("/api/v1/chat", headers=auth, json={"text": "yes", "reply_to": 7})
        assert bad.status_code == 400
        await ch.drain()
    assert seen == ["7"]


async def test_chat_typed_offline_says_when_it_was_written(parts, clock, tmp_path):
    ch, devices = parts
    auth = pair(devices)
    agent = FakeAgent()
    fast: list[object] = []

    async def note_time(msg):
        fast.append(msg.written)

    router = make_router(ch, agent)
    router.incoming_hooks.append(note_time)
    typed = datetime.now() - timedelta(hours=9)
    async with make_client(ch, devices, clock, tmp_path) as c, running(ch, router.handle):
        for body in ({"at": typed.timestamp()}, {"at": time.time() - 5}, {}):
            r = await c.post("/api/v1/chat", headers=auth, json={"text": "call Mum tomorrow", **body})
            assert r.json()["message"]["text"] == "call Mum tomorrow"
            await ch.drain()
    late, soon, plain = (p for _, p in agent.prompts)
    assert f"Written {typed:%A %Y-%m-%d %H:%M}" in late and soon == plain == "call Mum tomorrow"
    assert fast[0] is not None and fast[1:] == [None, None]


async def test_chat_stop_cancels_the_running_turn(parts, clock, tmp_path):
    ch, devices = parts
    auth = pair(devices)
    started = asyncio.Event()
    cancelled: list[bool] = []

    async def handle(msg):
        started.set()
        try:
            await asyncio.sleep(30)
        except asyncio.CancelledError:
            cancelled.append(True)
            raise

    async with make_client(ch, devices, clock, tmp_path) as c, running(ch, handle):
        await c.post("/api/v1/chat", headers=auth, json={"text": "long"})
        await started.wait()
        r = await c.post("/api/v1/chat/stop", headers=auth)
        assert r.json() == {"ok": True, "stopped": 1}
        await ch.drain()
        assert cancelled == [True]
        assert (await c.post("/api/v1/chat/stop", headers=auth)).json()["stopped"] == 0


async def test_chat_before_start_is_503(parts, clock, tmp_path):
    ch, devices = parts
    async with make_client(ch, devices, clock, tmp_path) as c:
        assert (await c.post("/api/v1/chat", headers=pair(devices), json={"text": "x"})).status_code == 503


async def test_streaming_edits_and_shared_session(tmp_path, clock):
    log = AppLog(tmp_path / "a.db", clock=clock)
    ch = AppChannel(log, USER, session="discord:7", clock=clock)
    agent = FakeAgent()
    agent.chunks = [
        "Hello there, this is a long streamed answer!",
        "Hello there, this is a long streamed answer! Done.",
    ]
    router = make_router(ch, agent, stream=True)
    async with running(ch, router.handle):
        await ch.incoming(USER, "go")
        await ch.drain()
    assert agent.prompts[0][0] == "discord:7"
    events = log.events_after(USER, 0)
    kinds = [e["type"] for e in events]
    assert kinds[:2] == ["message.created", "message.created"] and "message.edited" in kinds
    assert events[-1]["data"]["text"] == agent.chunks[-1]
    assert [m["text"] for m in log.history(USER)] == ["go", agent.chunks[-1]]
    log.close()


async def test_live_event_stream_typing_and_resume(parts):
    ch, _ = parts

    async def never():
        return False

    gen = event_stream(ch, 0, lambda e: e, never, ping_every=0.05)
    assert await anext(gen) == ": connected\n\n"
    nxt = asyncio.ensure_future(anext(gen))
    await asyncio.sleep(0)
    async with ch.typing(USER):
        pass
    assert (await nxt) == sse({"type": "typing", "data": {"active": True}})
    assert 'active": false' in await anext(gen)
    ids = await ch.send(OutgoingMessage(USER, "x"))
    out = await anext(gen)
    assert out.startswith("id: ") and "event: message.created" in out
    await ch.edit(USER, ids[0], "y")
    assert "event: message.edited" in await anext(gen)
    await ch.delete_message(USER, ids[0])
    assert "event: message.deleted" in await anext(gen)
    assert await anext(gen) == ": ping\n\n"
    await ch.stop()
    with pytest.raises(StopAsyncIteration):
        await anext(gen)
    assert not await ch.edit(USER, ids[0], "z")


async def test_reset_when_resume_point_was_pruned(parts, clock, tmp_path):
    ch, devices = parts
    for i in range(30):
        await ch.send(OutgoingMessage(USER, f"m{i}"))
    async with make_client(ch, devices, clock, tmp_path) as c:
        r = (await c.get("/api/v1/events?stream=0&last_event_id=2", headers=pair(devices))).json()
    assert r["reset"] and len(r["events"]) == 20


# --- actions, cards, files ---------------------------------------------------------------------


async def test_actions_cards_say_buttons_and_expiry(parts, clock, tmp_path):
    ch, devices = parts
    auth = pair(devices)
    clicks: list[str] = []
    agent = FakeAgent()
    router = make_router(ch, agent)

    async def on_action(label):
        clicks.append(label)

    card = Card("Task", buttons=[CardButton("Approve", "approve"), CardButton("Ask", "say:status?")])
    async with make_client(ch, devices, clock, tmp_path) as c, running(ch, router.handle):
        [mid] = await ch.send_actions(USER, "Done?", ["approve", "Later"], on_action, once=True, card=card)
        msg = ch.log.message(USER, mid)
        body = ch.present(msg)
        assert [b["action_id"] for b in body["card"]["buttons"]] == ["approve", "say:status?"]
        assert body["actions"] == [{"label": "Later", "action_id": "Later"}] and body["actions_open"]
        post = c.post
        assert (
            await post("/api/v1/actions", headers=auth, json={"message_id": mid, "action_id": "x"})
        ).status_code == 404
        r = await post("/api/v1/actions", headers=auth, json={"message_id": mid, "action_id": "approve"})
        assert r.status_code == 200
        await ch.drain()
        assert clicks == ["approve"] and not ch.present(ch.log.message(USER, mid))["actions_open"]
        r = await post("/api/v1/actions", headers=auth, json={"message_id": mid, "action_id": "Later"})
        assert r.status_code == 410  # once: closed after the first click
        r = await post("/api/v1/actions", headers=auth, json={"message_id": mid, "action_id": "say:status?"})
        assert r.status_code == 200
        await ch.drain()
        assert agent.prompts[-1] == (f"app:{USER}", "status?")
        [mid2] = await ch.send_actions(USER, "t", ["go"], on_action, timeout=10)
        clock.t += 11
        r = await post("/api/v1/actions", headers=auth, json={"message_id": mid2, "action_id": "go"})
        assert r.status_code == 410


async def test_attached_audio_is_served_with_signed_url(parts, clock, tmp_path):
    ch, devices = parts
    auth = pair(devices)
    [mid] = await ch.send(OutgoingMessage(USER, "hallo"))
    a = tmp_path / "speech.ogg"
    a.write_bytes(b"OggS")
    assert await ch.attach_audio(USER, mid, a) and not await ch.attach_audio(USER, "999", a)
    async with make_client(ch, devices, clock, tmp_path) as c:
        [m] = (await c.get("/api/v1/messages", headers=auth)).json()["messages"]
        assert m["audio"]["name"] == "speech.ogg" and "sig=" in m["audio"]["url"]
        assert (await c.get(m["audio"]["url"])).content == b"OggS"


async def test_outgoing_files_get_signed_short_lived_urls(parts, clock, tmp_path):
    ch, devices = parts
    auth = pair(devices)
    f = tmp_path / "report.txt"
    f.write_text("content")
    await ch.send(OutgoingMessage(USER, "here", files=[f]))
    async with make_client(ch, devices, clock, tmp_path) as c:
        [m] = (await c.get("/api/v1/messages", headers=auth)).json()["messages"]
        url = m["files"][0]["url"]
        assert m["files"][0]["name"] == "report.txt" and "sig=" in url
        r = await c.get(url)
        assert r.status_code == 200 and r.text == "content"
        assert (await c.get(url.replace("sig=", "sig=0"))).status_code == 403
        clock.t += 901
        assert (await c.get(url)).status_code == 403


# --- upload + location -------------------------------------------------------------------------


async def test_upload_becomes_attachment_message(parts, clock, tmp_path):
    ch, devices = parts
    auth = pair(devices)
    got: list[IncomingMessage] = []

    async def handler(msg):
        got.append(msg)

    async with make_client(ch, devices, clock, tmp_path) as c, running(ch, handler):
        r = await c.post(
            "/api/v1/upload",
            headers=auth,
            files={"file": ("../my photo.jpg", b"JPEG", "image/jpeg")},
            data={"text": "look", "client_msg_id": "u1"},
        )
        assert r.status_code == 200
        await ch.drain()
    [msg] = got
    att = msg.attachments[0]
    assert msg.text == "look" and msg.channel == "app" and msg.session_key == f"app:{USER}"
    assert att.filename == "my_photo.jpg" and att.content_type == "image/jpeg" and att.size == 4
    assert Path(att.path).parent == tmp_path / "inbox" and Path(att.path).read_bytes() == b"JPEG"
    assert r.json()["message"]["files"] == [{"name": "my_photo.jpg", "size": 4, "content_type": "image/jpeg"}]


async def test_upload_several_files_is_one_message(parts, clock, tmp_path):
    ch, devices = parts
    auth = pair(devices)
    got: list[IncomingMessage] = []

    async def handler(msg):
        got.append(msg)

    files = [("file", ("a.jpg", b"AAAA", "image/jpeg")), ("file", ("b.pdf", b"PDF", "application/pdf"))]
    async with make_client(ch, devices, clock, tmp_path, max_upload=10) as c, running(ch, handler):
        r = await c.post("/api/v1/upload", headers=auth, files=files, data={"text": "Job ad: both"})
        assert r.status_code == 200
        await ch.drain()
        too_big = [("file", ("c.bin", b"x" * 6, None)), ("file", ("d.bin", b"y" * 6, None))]
        assert (await c.post("/api/v1/upload", headers=auth, files=too_big)).status_code == 413
    [msg] = got
    assert msg.text == "Job ad: both"
    assert [a.filename for a in msg.attachments] == ["a.jpg", "b.pdf"]
    assert sorted(p.name.split("_", 2)[2] for p in (tmp_path / "inbox").iterdir()) == ["a.jpg", "b.pdf"]


async def test_location_delegates_to_ingest(parts, clock, tmp_path):
    ch, devices = parts
    auth = pair(devices)
    loc = FakeLocation()
    point = {"_type": "location", "lat": 52.5, "lon": 13.4, "tst": 1_700_000_000, "acc": 10}
    async with make_client(ch, devices, clock, tmp_path, location=loc, location_body=200) as c:
        r = await c.post("/api/v1/location", headers=auth, json=point)
        assert r.status_code == 200 and r.json() == []
        assert (await c.post("/api/v1/location", headers=auth, json=[1])).status_code == 400
        assert (await c.post("/api/v1/location", headers=auth, content=b"[" * 300)).status_code == 413
        assert (await c.post("/api/v1/location", json=point)).status_code == 401
    assert len(loc.got) == 1 and loc.got[0].lat == 52.5
    async with make_client(ch, devices, clock, tmp_path) as c:
        assert (await c.post("/api/v1/location", headers=auth, json=point)).status_code == 404


# --- zones + pause -------------------------------------------------------------------------------


def _real_location(tmp_path, clock):
    from personal_claude_assistant.board.store import KvStore
    from personal_claude_assistant.config import LocationConfig, ZoneConfig
    from personal_claude_assistant.location.service import LocationService
    from personal_claude_assistant.location.store import LocationStore

    zones = [
        ZoneConfig(name="home", lat=51.0, lon=7.0, placeholder=True),
        ZoneConfig(name="gym", lat=52.0, lon=13.0, radius_m=80),
    ]
    db = tmp_path / "loc.db"
    cfg = LocationConfig(enabled=True, zones=zones)
    return LocationService(cfg, LocationStore(db), KvStore(db), now_fn=clock)


async def test_zones_list_and_save(parts, clock, tmp_path, caplog):
    ch, devices = parts
    auth = pair(devices)
    svc = _real_location(tmp_path, clock)
    async with make_client(ch, devices, clock, tmp_path, location=svc) as c:
        r = await c.get("/api/v1/zones", headers=auth)
        assert r.status_code == 200
        body = r.json()
        assert [z["name"] for z in body["zones"]] == ["gym"]  # placeholder excluded
        assert body["zones"][0]["radius_m"] == 80 and body["paused"] is False
        r = await c.post("/api/v1/zones", headers=auth, json={"name": "home", "lat": 52.5, "lon": 13.4})
        assert r.status_code == 200 and r.json()["ok"]
        home = svc.saved_home()
        assert home is not None and home.lat == 52.5 and home.radius_m == 150
        with caplog.at_level("INFO"):
            r = await c.post("/api/v1/zones", headers=auth, json={"name": "grandma", "lat": 52.6, "lon": 13})
        logged = " ".join(m.getMessage() for m in caplog.records)
        assert r.status_code == 200 and "saved a place" in logged and "grandma" not in logged
        tiny = {"name": "x", "lat": 52.5, "lon": 13.4, "radius_m": 1}
        bad = await c.post("/api/v1/zones", headers=auth, json=tiny)
        assert bad.status_code == 400 and "radius" in bad.json()["detail"]
        no_fix = await c.post("/api/v1/zones", headers=auth, json={"name": "work"})
        assert no_fix.status_code == 400 and "No position" in no_fix.json()["detail"]
        r = await c.post("/api/v1/zones", headers=auth, json={"name": "y", "lat": "1"})
        assert r.status_code == 400
        assert (await c.get("/api/v1/zones")).status_code == 401
    async with make_client(ch, devices, clock, tmp_path) as c:
        assert (await c.get("/api/v1/zones", headers=auth)).status_code == 404
    svc.store.close()


async def test_location_pause_and_resume(parts, clock, tmp_path):
    ch, devices = parts
    auth = pair(devices)
    svc = _real_location(tmp_path, clock)
    async with make_client(ch, devices, clock, tmp_path, location=svc) as c:
        r = await c.post("/api/v1/location/pause", headers=auth, json={"hours": 2})
        assert r.status_code == 200 and r.json()["paused"] and r.json()["paused_until"] == clock.t + 7200
        r = await c.post("/api/v1/location/pause", headers=auth)
        assert r.json()["paused"] and r.json()["paused_until"] is None and svc.is_paused()
        assert (await c.get("/api/v1/zones", headers=auth)).json()["paused"] is True
        assert (await c.post("/api/v1/location/pause", headers=auth, json={"hours": -1})).status_code == 400
        r = await c.post("/api/v1/location/resume", headers=auth)
        assert r.status_code == 200 and r.json()["paused"] is False and not svc.is_paused()
    svc.store.close()


async def test_briefing_prefs_endpoints(parts, clock, tmp_path):
    from personal_claude_assistant.board.store import KvStore
    from personal_claude_assistant.routines.brief_prefs import BriefPrefs

    class Svc:
        prefs = BriefPrefs(KvStore(tmp_path / "kv.db"))

        def brief_prefs(self, person="default"):
            return {"prefs": self.prefs.get(person)}

        def set_brief_prefs(self, prefs, person="default"):
            self.prefs.put(prefs, person)
            return self.brief_prefs(person)

    ch, devices = parts
    auth = pair(devices)
    async with make_client(ch, devices, clock, tmp_path) as c:
        assert (await c.get("/api/v1/briefing/prefs", headers=auth)).status_code == 404
    async with make_client(ch, devices, clock, tmp_path, brief_prefs=Svc()) as c:
        assert (await c.get("/api/v1/briefing/prefs", headers=auth)).json() == {"prefs": {}}
        r = await c.put("/api/v1/briefing/prefs", headers=auth, json={"prefs": {"markets": "off"}})
        assert r.json() == {"prefs": {"markets": "off"}}
        assert (
            await c.put("/api/v1/briefing/prefs", headers=auth, json={"prefs": {"x": "off"}})
        ).status_code == 400
        assert (await c.put("/api/v1/briefing/prefs", headers=auth, json={"prefs": 3})).status_code == 400
        assert (await c.post("/api/v1/briefing/opened", headers=auth, json={"section": "mail"})).json() == {
            "ok": True
        }
        assert (
            await c.post("/api/v1/briefing/opened", headers=auth, json={"section": "zzz"})
        ).status_code == 400
        assert (await c.get("/api/v1/briefing/prefs")).status_code == 401


async def test_briefing_spoken_and_switches_endpoints(parts, clock, tmp_path):
    class Svc:
        got = None

        def set_brief_prefs(self, prefs, person="default", switches=None):
            self.got = (prefs, switches)
            return {"switches": switches}

        def briefing_spoken(self):
            return {"text": "Good morning.", "at": None}

    ch, devices = parts
    auth = pair(devices)
    svc = Svc()
    async with make_client(ch, devices, clock, tmp_path, brief_prefs=svc) as c:
        r = await c.get("/api/v1/briefing/spoken", headers=auth)
        assert r.json() == {"text": "Good morning.", "at": None}
        r = await c.put("/api/v1/briefing/prefs", headers=auth, json={"sections": {"money": False}})
        assert r.json() == {"switches": {"money": False}} and svc.got == (None, {"money": False})
        bad = await c.put("/api/v1/briefing/prefs", headers=auth, json={"sections": {"money": "no"}})
        assert bad.status_code == 400
        assert (await c.put("/api/v1/briefing/prefs", headers=auth, json={})).status_code == 400
        assert (await c.get("/api/v1/briefing/spoken")).status_code == 401


async def test_briefing_wake_tomorrow_and_hero_endpoints(parts, clock, tmp_path):
    class Svc:
        def __init__(self):
            self.notes, self.wakes = [], []

        def set_brief_prefs(self, prefs, person="default"):
            return {}

        def wake(self, reason):
            if reason not in ("first_unlock",):
                raise ValueError("bad reason")
            self.wakes.append(reason)
            return {"ok": True, "delivered": True, "why": reason}

        def set_tomorrow(self, text):
            self.notes.append(text)
            return "2026-03-11"

    async def hero(refresh=False):
        return {"items": [], "leads": [{"text": "x"}], "refreshed": refresh}

    ch, devices = parts
    auth = pair(devices)
    svc = Svc()
    async with make_client(ch, devices, clock, tmp_path, brief_prefs=svc, briefing=hero) as c:
        r = await c.post("/api/v1/briefing/wake", headers=auth, json={"reason": "first_unlock"})
        assert r.json() == {"ok": True, "delivered": True, "why": "first_unlock"}
        assert (await c.post("/api/v1/briefing/wake", headers=auth, json={"reason": "x"})).status_code == 400
        r = await c.post("/api/v1/briefing/tomorrow", headers=auth, json={"text": "call the bank"})
        assert r.json() == {"ok": True, "for": "2026-03-11"} and svc.notes == ["call the bank"]
        assert (
            await c.post("/api/v1/briefing/tomorrow", headers=auth, json={"text": " "})
        ).status_code == 400
        assert (await c.get("/api/v1/briefing/today?refresh=1", headers=auth)).json()["refreshed"] is True
        assert (await c.post("/api/v1/briefing/wake", json={"reason": "first_unlock"})).status_code == 401
    async with make_client(ch, devices, clock, tmp_path, briefing=lambda: {"items": ["a"]}) as c:
        assert (await c.get("/api/v1/briefing/today", headers=auth)).json() == {"items": ["a"]}


# --- app self-update ---------------------------------------------------------------------------


def make_apk(tmp_path, code=27, name="0.4.4"):
    d = tmp_path / "apk"
    d.mkdir(exist_ok=True)
    (d / "app-debug.apk").write_bytes(b"PK-fake-apk")
    meta = {"elements": [{"versionCode": code, "versionName": name, "outputFile": "app-debug.apk"}]}
    (d / "output-metadata.json").write_text(json.dumps(meta))
    return d / "app-debug.apk"


async def test_app_update_info_and_download(parts, clock, tmp_path):
    import hashlib

    ch, devices = parts
    auth = pair(devices)
    apk = make_apk(tmp_path)
    async with make_client(ch, devices, clock, tmp_path, apk_path=apk) as c:
        assert (await c.get("/api/v1/app/update")).status_code == 401
        assert (await c.get("/api/v1/app/apk")).status_code == 401
        info = (await c.get("/api/v1/app/update", headers=auth)).json()
        assert info["version"] == "0.4.4" and info["versionCode"] == 27 and info["size"] == 11
        assert info["sha256"] == hashlib.sha256(b"PK-fake-apk").hexdigest() and info["built_at"]
        r = await c.get("/api/v1/app/apk", headers=auth)
        assert r.status_code == 200 and r.content == b"PK-fake-apk"


async def test_app_update_unavailable_and_cache(parts, clock, tmp_path):
    ch, devices = parts
    auth = pair(devices)
    async with make_client(ch, devices, clock, tmp_path) as c:  # not configured
        assert (await c.get("/api/v1/app/update", headers=auth)).json() == {"available": False}
        assert (await c.get("/api/v1/app/apk", headers=auth)).status_code == 404
    async with make_client(ch, devices, clock, tmp_path, apk_path=tmp_path / "none.apk") as c:
        assert (await c.get("/api/v1/app/update", headers=auth)).json() == {"available": False}
    from personal_claude_assistant.app_api.update import ApkSource

    src = ApkSource(make_apk(tmp_path))
    first = src.info()
    src._hashed = (src._hashed[0], src._hashed[1], "cached")  # same mtime: served from the cache
    assert src.info()["sha256"] == "cached" and first["sha256"] != "cached"


async def test_app_update_follows_channel(parts, clock, tmp_path):
    from personal_claude_assistant.app_api.release import release_build

    ch, devices = parts
    auth = pair(devices)
    apk = make_apk(tmp_path, code=10, name="0.5.1")
    data = tmp_path / "data"
    kw = {"apk_path": apk, "release_data_dir": data}
    async with make_client(ch, devices, clock, tmp_path, role="user", update_channel="major", **kw) as c:
        r = (await c.get("/api/v1/app/update", headers=auth)).json()
        assert r["available"] is False and "major only" in r["channel_label"]
        assert (await c.get("/api/v1/app/apk", headers=auth)).status_code == 404
        release_build(apk, data / "app_release")
        make_apk(tmp_path, code=11, name="0.5.2")  # newer build, same minor: not offered
        info = (await c.get("/api/v1/app/update", headers=auth)).json()
        assert info["version"] == "0.5.1" and info["channel"] == "major"
        make_apk(tmp_path, code=20, name="0.6.0")
        assert (await c.get("/api/v1/app/update", headers=auth)).json()["version"] == "0.6.0"
    async with make_client(ch, devices, clock, tmp_path, role="user", **kw) as c:  # the default for everyone
        assert (await c.get("/api/v1/app/update", headers=auth)).json()["channel"] == "every"


async def test_app_newer_than_the_server_is_not_offered(parts, clock, tmp_path):
    ch, devices = parts
    auth = pair(devices)
    apk = make_apk(tmp_path, code=99, name="1.3.0")  # the test server is 1.2
    async with make_client(ch, devices, clock, tmp_path, apk_path=apk) as c:
        assert (await c.get("/api/v1/app/update", headers=auth)).json() == {"available": False}
        assert (await c.get("/api/v1/app/apk", headers=auth)).status_code == 404
        assert (await c.post("/api/v1/app/download-code", headers=auth)).status_code == 404


async def test_download_page_code_and_link(parts, clock, tmp_path):
    from personal_claude_assistant.app_api.download import LINK_TTL, download_link

    ch, devices = parts
    auth = pair(devices)
    async with make_client(ch, devices, clock, tmp_path, apk_path=make_apk(tmp_path)) as c:
        page = await c.get("/api/v1/app/get", headers={"Accept-Language": "de-DE,en;q=0.5"})
        assert page.status_code == 200 and "Herunterladen" in page.text and "0.4.4" not in page.text
        assert "default-src 'none'" in page.headers["content-security-policy"]
        assert "Download" in (await c.get("/api/v1/app/get")).text

        assert (await c.post("/api/v1/app/download-code")).status_code == 401
        d = (await c.post("/api/v1/app/download-code", headers=auth)).json()
        assert download_link("https://h.example/", d["code"]) == f"https://h.example{d['path']}#{d['code']}"
        # it only downloads: never a device token, and a pairing code is no download code
        body = {"code": d["code"], "device_name": "x"}
        assert (await c.post("/api/v1/pair", json=body)).status_code == 401
        pairing, _ = devices.new_code(USER)
        assert (await c.post("/api/v1/app/get/link", json={"code": pairing})).status_code == 401

        r = await c.post("/api/v1/app/get/link", json={"code": d["code"].lower()})
        assert r.status_code == 200 and r.json()["version"] == "0.4.4"
        url = "/api/v1/app/" + r.json()["url"]
        assert (await c.post("/api/v1/app/get/link", json={"code": d["code"]})).status_code == 401  # once
        got = await c.get(url)
        assert got.content == b"PK-fake-apk" and "attachment" in got.headers["content-disposition"]
        assert (await c.get(url)).status_code == 200  # a broken download can be repeated
        for bad in (
            url[:-1] + ("0" if url[-1] != "0" else "1"),
            "/api/v1/app/get/apk",
            url.replace("exp=", "exp=9"),
        ):
            assert (await c.get(bad)).status_code == 403
        clock.t += LINK_TTL + 1
        assert (await c.get(url)).status_code == 403

        late, _ = devices.new_download_code()
        clock.t += 601
        assert (await c.post("/api/v1/app/get/link", json={"code": late})).status_code == 401


async def test_wrong_download_codes_lock_out_only_who_sent_them(parts, clock, tmp_path):
    """Through uvicorn's proxy handling, as the server runs it: behind the local proxy every request comes
    from loopback, and X-Forwarded-For (believed from there only) tells the clients apart."""
    from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

    ch, devices = parts
    async with make_client(ch, devices, clock, tmp_path, apk_path=make_apk(tmp_path)) as c:
        app = ProxyHeadersMiddleware(c._transport.app, trusted_hosts="127.0.0.1")

        async def send(code, forwarded, peer="127.0.0.1"):
            tr = httpx.ASGITransport(app=app, client=(peer, 1))
            async with httpx.AsyncClient(transport=tr, base_url="http://t") as x:
                h = {"X-Forwarded-For": forwarded}
                return (await x.post("/api/v1/app/get/link", json={"code": code}, headers=h)).status_code

        def fresh():
            return devices.new_download_code()[0]

        assert [await send(fresh(), "192.0.2.1") for _ in range(12)] == [200] * 12  # good codes do not count
        assert [await send("NOPE2345", "192.0.2.1") for _ in range(11)] == [401] * 10 + [429]
        good = fresh()
        assert await send(good, "192.0.2.1") == 429  # guessing stops, also with a right guess
        assert await send(good, "192.0.2.2") == 200  # everybody else goes on
        # not from the proxy: the header is made up, the address counts
        got = [await send("NOPE2345", f"192.0.2.{n}", peer="198.51.100.7") for n in range(10, 21)]
        assert got == [401] * 10 + [429]
        # one IPv6 network is one client: it has more addresses than codes exist
        got = [await send("NOPE2345", f"2606:4700:0:1::{n:x}") for n in range(1, 12)]
        assert got == [401] * 10 + [429]
        clock.t += 61
        assert await send(fresh(), "192.0.2.1") == 200


async def test_download_code_survives_a_server_without_an_app(parts, clock, tmp_path):
    ch, devices = parts
    code, _ = devices.new_download_code()
    async with make_client(ch, devices, clock, tmp_path) as c:
        assert (await c.post("/api/v1/app/get/link", json={"code": code})).status_code == 404
    assert devices.redeem_download(code) and not devices.redeem_download(code)


def test_apk_path_falls_back_to_code_checkout(tmp_path):
    from pathlib import Path

    from personal_claude_assistant.wiring.web import _apk_path

    rel = Path("android/app/build/outputs/apk/debug/app-debug.apk")
    repo = Path(__file__).resolve().parents[1]
    got = _apk_path(tmp_path, rel)  # instance dir has no android/ build
    assert got == (repo / rel if (repo / rel).exists() else tmp_path / rel)
    (tmp_path / rel).parent.mkdir(parents=True)
    (tmp_path / rel).write_bytes(b"x")
    assert _apk_path(tmp_path, rel) == tmp_path / rel  # instance-local copy wins
    assert _apk_path(tmp_path, Path("/abs/x.apk")) == Path("/abs/x.apk")


def test_apk_watcher_announces_changes_not_the_first_look(tmp_path):
    import os

    from personal_claude_assistant.app_api.update import ApkSource, ApkWatcher

    class Chan:
        sent: list = []

        def broadcast(self, t, d):
            self.sent.append((t, d))

    apk = make_apk(tmp_path)
    ch = Chan()
    w = ApkWatcher(ApkSource(apk), ch)
    assert w.check() is False and ch.sent == []  # baseline
    assert w.check() is False  # unchanged
    os.utime(apk, (1, apk.stat().st_mtime + 100))
    assert w.check() is True and ch.sent == [("app_update", {"versionCode": 27})]


# --- app settings (language) -------------------------------------------------------------------


async def test_app_language_is_stored_and_beats_config(parts, clock, tmp_path):
    from personal_claude_assistant.core import notice

    ch, devices = parts
    auth = pair(devices)
    f = tmp_path / "data" / "app_settings.json"
    notice.use_app_settings(f)
    try:
        assert notice.t("de", "allow") == "Erlauben"  # no file yet: the configured language
        async with make_client(ch, devices, clock, tmp_path, settings_file=f) as c:
            assert (await c.post("/api/v1/app/settings", json={"language": "en"})).status_code == 401
            r = await c.post("/api/v1/app/settings", json={"language": "en"}, headers=auth)
            assert r.status_code == 200 and r.json() == {"language": "en"}
            assert (
                await c.post("/api/v1/app/settings", json={"language": "xx"}, headers=auth)
            ).status_code == 400
        assert json.loads(f.read_text()) == {"language": "en"}
        assert notice.t("de", "allow") == "Allow"  # the app's choice wins
        f.write_text("not json")
        assert notice.t("de", "allow") == "Erlauben"  # unreadable file: back to config
    finally:
        notice.use_app_settings(None)


async def test_app_settings_unavailable_without_file(parts, clock, tmp_path):
    ch, devices = parts
    async with make_client(ch, devices, clock, tmp_path) as c:
        r = await c.post("/api/v1/app/settings", json={"language": "en"}, headers=pair(devices))
        assert r.status_code == 404


async def test_app_notifications_validated_stored_and_preferred_by_gate(parts, clock, tmp_path):
    from datetime import UTC, datetime

    from personal_claude_assistant.core.noticegate import NoticeGate

    ch, devices = parts
    auth = pair(devices)
    f = tmp_path / "data" / "app_settings.json"
    g = NoticeGate(tmp_path / "n.db", "22:00-07:00", ["12:30"], UTC, "en", overrides=f)
    assert g.window is not None and len(g.times) == 1  # no file: config
    async with make_client(ch, devices, clock, tmp_path, settings_file=f) as c:
        url = "/api/v1/app/notifications"
        assert (await c.get(url)).status_code == 401
        assert (await c.get(url, headers=auth)).json() == {"quiet": "", "digests": []}
        for bad in ({"quiet": "25:00-07:00"}, {"quiet": "22:00"}, {"quiet": "", "digests": ["xx"]}):
            assert (await c.post(url, json=bad, headers=auth)).status_code == 400
        r = await c.post(url, json={"quiet": "23:00-06:30", "digests": ["18:00", "9:05"]}, headers=auth)
        assert r.json() == {"quiet": "23:00-06:30", "digests": ["09:05", "18:00"]}
        assert (await c.get(url, headers=auth)).json() == r.json()
    assert g.window.start.hour == 23 and [x.hour for x in g.times] == [9, 18]  # the app's choice wins
    assert g.quiet_now(datetime(2026, 1, 1, 23, 30, tzinfo=UTC))
    f.write_text(json.dumps({"quiet": "", "digests": []}))
    assert g.window is None and g.times == [] and not g.active  # explicitly switched off


class _Ops:
    def __init__(self):
        self.restarted = []

    async def instances(self):
        return [
            {
                "name": "alex",
                "person": "Alex",
                "enabled": True,
                "role": "admin",
                "up": True,
                "summary": {"version": "0.4.11", "errors_24h": 2, "doctor_failing": 1},
            },
            {"name": "sam", "person": "Sam", "enabled": True, "role": "user", "up": False, "summary": {}},
        ]

    def restart_instance(self, name):
        self.restarted.append(name)
        return f"restarting {name}"


async def test_admin_instances_only_for_the_admin(parts, clock, tmp_path):
    ch, devices = parts
    auth = pair(devices)
    ops = _Ops()
    async with make_client(ch, devices, clock, tmp_path, role="admin", admin_ops=ops) as c:
        assert (await c.get("/api/v1/admin/instances")).status_code == 401
        r = (await c.get("/api/v1/admin/instances", headers=auth)).json()
        assert r["issues"] == 3 and [i["name"] for i in r["instances"]] == ["alex", "sam"]
        assert r["instances"][1]["issues"] == 1 and r["instances"][0]["version"] == "0.4.11"
        ok = await c.post("/api/v1/admin/instances/sam/restart", headers=auth)
        assert ok.json() == {"status": "restarting sam"} and ops.restarted == ["sam"]
        assert (await c.post("/api/v1/admin/instances/nope/restart", headers=auth)).status_code == 404
    async with make_client(ch, devices, clock, tmp_path, role="user", admin_ops=ops) as c:
        assert (await c.get("/api/v1/admin/instances", headers=auth)).status_code == 403
        assert (await c.post("/api/v1/admin/instances/sam/restart", headers=auth)).status_code == 403


# --- auth and body-handling edges --------------------------------------------------------------


async def test_token_of_another_users_device_is_forbidden(parts, clock, tmp_path):
    ch, devices = parts
    code, _ = devices.new_code("someone-else")
    token, _ = devices.redeem(code, "Other")
    async with make_client(ch, devices, clock, tmp_path) as c:
        r = await c.get("/api/v1/status", headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 403


async def test_chunked_body_without_length_is_capped(parts, clock, tmp_path):
    ch, devices = parts
    auth = pair(devices)

    async def body():
        for _ in range(70):
            yield b"a" * 1000  # no Content-Length: the cap must hold while streaming

    async with make_client(ch, devices, clock, tmp_path) as c, running(ch, _noop):
        r = await c.post("/api/v1/chat", headers=auth, content=body())
    assert r.status_code == 413


@pytest.mark.parametrize("raw", [b"{not json", b"[1, 2]", b'"text"', b""])
async def test_invalid_or_non_object_json_is_400(parts, clock, tmp_path, raw):
    ch, devices = parts
    auth = pair(devices)
    async with make_client(ch, devices, clock, tmp_path) as c, running(ch, _noop):
        r = await c.post("/api/v1/chat", headers=auth, content=raw)
    assert r.status_code == 400


async def test_upload_needs_content_length(parts, clock, tmp_path):
    ch, devices = parts
    auth = pair(devices)

    async def body():
        yield b"--x--\r\n"

    async with make_client(ch, devices, clock, tmp_path) as c, running(ch, _noop):
        headers = {**auth, "Content-Type": "multipart/form-data; boundary=x"}
        r = await c.post("/api/v1/upload", headers=headers, content=body())
    assert r.status_code == 411


async def test_app_command_revoke_and_failed_qr_falls_back_to_text(parts, tmp_path):
    _, devices = parts
    pair(devices, "Pixel")

    class BrokenCh:
        async def send(self, msg):
            raise RuntimeError("upload failed")

    handle = app_command(
        devices, USER, "https://box.example.ts.net", {"discord": BrokenCh()}, tmp_path / "tmp"
    )
    m = IncomingMessage("discord", "c", USER, "/app", message_id="m")
    assert await handle(m, "revoke") == "Usage: /app revoke <name>"
    assert "No active device" in await handle(m, "revoke Nope")
    assert "Revoked 1" in await handle(m, "revoke pixel")
    assert devices.list() == []
    text = await handle(m, "pair")
    assert "Pairing code: **" in text  # QR failed: the text still reaches the user
    assert not list((tmp_path / "tmp").iterdir())  # and the PNG is not left behind
    app_msg = IncomingMessage("app", USER, USER, "/app revoke x")
    assert "from Discord" in await handle(app_msg, "revoke x")
