"""Connections: status API, phone calendar sync + CalendarSource, command queue, calendar writes by phone,
contacts/media tools, home, Hue pairing, mail login, keyless driving. Fakes only, no network."""

import asyncio
import json
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import httpx
import pytest
from fakes import Clock
from fastapi import APIRouter, FastAPI

from personal_claude_assistant.calendar_g.client import CalendarError
from personal_claude_assistant.config import Settings
from personal_claude_assistant.connections import mail as mailmod
from personal_claude_assistant.connections import tools as ctools
from personal_claude_assistant.connections.api import add_routes
from personal_claude_assistant.connections.calwrite import QUEUED_TEXT
from personal_claude_assistant.connections.commands import CommandQueue
from personal_claude_assistant.connections.home import apply_home_override
from personal_claude_assistant.connections.hue_pair import HuePairing
from personal_claude_assistant.connections.phone_calendar import PhoneCalendarStore
from personal_claude_assistant.connections.service import ConnectionsService
from personal_claude_assistant.connections.source import CalendarSource
from personal_claude_assistant.connections.store import ConnectionsStore
from personal_claude_assistant.driving.keyless import KeylessDrivingClient, rush_factor
from personal_claude_assistant.driving.service import route_text
from personal_claude_assistant.tools import calendar as caltools

TZ = ZoneInfo("Europe/Berlin")


class BroadcastChannel:
    def __init__(self) -> None:
        self.online = True
        self.sent: list[tuple[str, dict]] = []

    def has_listeners(self) -> bool:
        return self.online

    def broadcast(self, type_, data) -> None:
        self.sent.append((type_, data))


class FakeGoogle:
    def __init__(self, ok=True) -> None:
        self.ok = ok
        self.on_change: list = []
        self.tz = TZ

        class Tok:
            def available(_s) -> bool:
                return self.ok

        self.tokens = Tok()

    async def events(self, start, end):
        return []


def day(clock, offset=0, h=9):
    d = datetime.fromtimestamp(clock.t, TZ).date() + timedelta(days=offset)
    return datetime(d.year, d.month, d.day, h, tzinfo=TZ)


def payload(clock, **extra):
    return {
        "calendars": [
            {
                "id": "c1",
                "name": "Work",
                "color": "#fff",
                "account": "alex@example.com",
                "events": [
                    {"id": "e1", "start": day(clock).isoformat(), "end": day(clock, h=10).isoformat(),
                     "all_day": False, "title": "Standup", "location": "Room 1", "notes": "secret",
                     "attendees": ["sam"]},
                    {"id": "e2", "start": day(clock, 60).isoformat(), "end": day(clock, 60, 10).isoformat(),
                     "all_day": False, "title": "Far away"},
                    {"id": "e3", "start": day(clock, 1, 0).date().isoformat(),
                     "end": day(clock, 2, 0).date().isoformat(), "all_day": True, "title": "Holiday"},
                ],
            }
        ],
        **extra,
    }  # fmt: skip


@pytest.fixture
def clock():
    return Clock(datetime(2026, 12, 14, 8, 0, tzinfo=TZ).timestamp())


@pytest.fixture
def rig(tmp_path, clock):
    settings = Settings(data_dir=tmp_path)
    settings.connections.command_timeout_seconds = 0.05
    settings.connections.media_timeout_seconds = 0.05
    phone = PhoneCalendarStore(tmp_path / "calendar_phone.db", TZ, clock)
    source = CalendarSource(phone, None, TZ, "auto", 6, clock)
    chan = BroadcastChannel()
    q = CommandQueue(tmp_path / "connections.db", 3600, clock)
    q.bind(chan)
    ticks = [0.0]

    async def tick_sleep(s):  # fake time: each sleep advances the pairing clock, no real waiting
        ticks[0] += s
        await asyncio.sleep(0)

    pairing = HuePairing(
        tmp_path / "hue" / "c.json",
        _noop_discover,
        _noop_post,
        seconds=6,
        poll=2,
        sleep=tick_sleep,
        clock=lambda: ticks[0],
    )
    svc = ConnectionsService(
        settings, ConnectionsStore(tmp_path / "connections.json", clock), source, q, pairing
    )
    source.connections = svc
    return svc, chan, settings


async def _noop_discover():
    return "bridge.local"


async def _nosleep(s):
    await asyncio.sleep(0)


async def _noop_post(host, body):
    return [{"error": {"type": 101}}]


async def answer(chan, queue, result, after=0.0):
    """Play the phone: ack the next published command."""
    for _ in range(200):
        if chan.sent:
            _, ev = chan.sent[-1]
            queue.ack(ev["id"], result)
            return ev
        await asyncio.sleep(0.005)


def client(svc):
    app = FastAPI()
    router = APIRouter(prefix="/api/v1")

    class D:
        name = "Pixel"

    add_routes(router, lambda: D(), svc)
    app.include_router(router)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")


# --- phone calendar + source ---------------------------------------------------------------------


async def test_sync_replaces_per_calendar_and_drops_outside_window(rig, clock):
    svc, _, _ = rig
    async with client(svc) as c:
        r = await c.post("/api/v1/calendar/sync", json=payload(clock))
        assert r.json() == {"ok": True, "calendars": 1, "events": 2, "dropped": 1}
        again = payload(clock)
        again["calendars"][0]["events"] = again["calendars"][0]["events"][:1]
        await c.post("/api/v1/calendar/sync", json=again)
        assert (await c.post("/api/v1/calendar/sync", json={"calendars": "x"})).status_code == 400
    evs = await svc.source.events(day(clock, 0, 0), day(clock, 5, 0))
    assert [e.title for e in evs] == ["Standup"]
    assert svc.phone.get_event("e1").location == "Room 1"


async def test_notes_and_attendees_only_when_allowed(rig, clock):
    svc, _, _ = rig
    svc.phone.sync(payload(clock))
    import sqlite3

    row = (
        sqlite3.connect(svc.phone.path)
        .execute("SELECT notes, attendees FROM events WHERE id='e1'")
        .fetchone()
    )
    assert row == ("", "")
    svc.save("calendar", {"share_notes": True, "share_attendees": True})
    svc.sync_calendar(payload(clock))
    row = (
        sqlite3.connect(svc.phone.path)
        .execute("SELECT notes, attendees FROM events WHERE id='e1'")
        .fetchone()
    )
    assert row[0] == "secret" and "sam" in row[1]


async def test_phone_calendar_named_after_its_account_shows_no_address(rig, clock):
    svc, _, _ = rig
    p = payload(clock)
    p["calendars"][0]["name"] = "alex@example.com"  # the account's own calendar, never renamed
    shared = {"id": "c2", "name": "pat@example.org", "account": "alex@example.com", "events": []}
    p["calendars"].append(shared)
    svc.phone.sync(p)
    start = day(clock, 0, 0)
    events = svc.phone.events(start, start + timedelta(days=1))
    assert [e.calendar for e in events] == ["primary"]
    assert svc.phone.get_event("e1").calendar == "primary"
    assert [c.shown for c in svc.phone.calendars()] == ["primary", "pat"]
    # the app's own list keeps the names as the phone has them
    assert [c.name for c in svc.phone.calendars()] == ["alex@example.com", "pat@example.org"]
    for name in ("primary", "alex@example.com", "c1"):
        assert svc.phone.resolve_calendar(name).id == "c1"
    with pytest.raises(Exception) as e:
        svc.phone.resolve_calendar("nope")
    assert "@" not in str(e.value)


async def test_source_auto_phone_fresh_then_google_then_none(rig, clock, tmp_path):
    svc, _, _ = rig
    src = svc.source
    with pytest.raises(CalendarError):
        await src.day(datetime.fromtimestamp(clock.t, TZ).date())
    assert src.active() is None and not src.tokens.available()
    src.phone.sync(payload(clock))
    assert src.active() == "phone" and src.as_of() is None
    clock.t += 7 * 3600  # stale
    assert src.active() == "phone" and src.as_of() is not None  # nothing better: stale beats nothing
    src.google = FakeGoogle(ok=True)
    assert src.active() == "google"
    src.google = FakeGoogle(ok=False)
    src.provider = "google"
    assert src.active() is None
    src.provider = "ics"
    assert src.active() is None
    src.provider = "phone"
    assert src.active() == "phone"


async def test_briefing_says_as_of_when_older_than_an_hour(rig, clock):
    from personal_claude_assistant.routines.collectors import CollectCtx, calendar

    svc, _, _ = rig
    svc.phone.sync(payload(clock))
    ctx = CollectCtx(
        datetime.fromtimestamp(clock.t, TZ).replace(tzinfo=None),
        None,
        None,
        None,
        None,
        None,
        None,
        None,
        None,
    )
    ctx.calendar = svc.source
    assert not any("as of" in x for x in await calendar(ctx, "morning"))
    clock.t += 2 * 3600
    lines = await calendar(ctx, "morning")
    assert lines[-1].startswith("(calendar as of 08:00")


async def test_status_and_last_sent_summary(rig, clock):
    svc, _, settings = rig
    async with client(svc) as c:
        st = (await c.get("/api/v1/connections")).json()["connections"]
        assert set(st) == {
            "calendar",
            "health",
            "location",
            "home",
            "hue",
            "mail",
            "music",
            "driving",
            "contacts",
        }
        assert st["calendar"]["state"] == "off"
        await c.post("/api/v1/calendar/sync", json=payload(clock))
        cal = (await c.get("/api/v1/connections")).json()["connections"]["calendar"]
        assert cal["state"] == "on" and cal["source"] == "phone"
        assert cal["last_sent_summary"] == "08:00, 2 events"
        assert cal["settings"]["calendars"][0]["name"] == "Work"
        saved = (await c.post("/api/v1/connections/contacts", json={"settings": {"enabled": True}})).json()
        assert saved["state"] == "on"
        assert (await c.post("/api/v1/connections/nope", json={})).status_code == 404


async def test_disconnect_deletes_stored_data(rig, clock, tmp_path):
    svc, _, _ = rig
    async with client(svc) as c:
        await c.post("/api/v1/calendar/sync", json=payload(clock))
        await c.post("/api/v1/connections/calendar", json={"share_notes": True})
        r = await c.delete("/api/v1/connections/calendar")
        assert "phone calendar data" in r.json()["deleted"]
        assert svc.phone.calendars() == [] and svc.phone.last_sync() is None
        assert svc.store.settings("calendar") == {} and svc.store.last("calendar") is None
        assert (await c.get("/api/v1/connections")).json()["connections"]["calendar"]["state"] == "off"
        # music: aliases go too
        svc.store.set_alias("focus", "spotify:playlist:abc")
        await c.delete("/api/v1/connections/music")
        assert svc.store.aliases() == {}
        assert (await c.delete("/api/v1/connections/nope")).status_code == 404


# --- command queue ---------------------------------------------------------------------------------


async def test_command_ack_flow_and_queue_when_offline(rig):
    svc, chan, _ = rig
    q = svc.commands
    t = asyncio.create_task(q.send("calendar.write", {"op": "create"}, timeout=1, persist=True))
    ev = await answer(chan, q, {"ok": True})
    out = await t
    assert out.state == "done" and ev["type"] == "calendar.write" and chan.sent[0][0] == "command"
    # no ack in time -> queued, kept for the phone's next GET /commands
    out = await q.send("calendar.write", {"op": "delete"}, timeout=0.02, persist=True)
    assert out.state == "queued" and [c["id"] for c in q.pending()] == [out.id]
    chan.online = False
    assert (await q.send("calendar.write", {"op": "x"}, timeout=1, persist=True)).state == "queued"
    assert len(q.pending()) == 2
    async with client(svc) as c:
        assert len((await c.get("/api/v1/commands")).json()["commands"]) == 2
        assert (
            await c.post(f"/api/v1/commands/{out.id}/ack", json={"result": {"ok": True}})
        ).status_code == 200
        assert (await c.post("/api/v1/commands/nope/ack", json={"result": {}})).status_code == 404
    assert len(q.pending()) == 1
    # ephemeral commands are never stored and say unreachable
    assert (await q.send("media.control", {}, timeout=1)).state == "unreachable"
    chan.online = True
    assert (await q.send("media.control", {}, timeout=0.02)).state == "unreachable"
    assert len(q.pending()) == 1


async def test_pending_expire(rig, clock):
    svc, chan, _ = rig
    chan.online = False
    await svc.commands.send("calendar.write", {}, timeout=1, persist=True)
    clock.t += 2 * 3600
    assert svc.commands.pending() == []


async def test_finished_commands_are_deleted_after_the_ttl(rig, clock):
    import sqlite3

    svc, chan, _ = rig
    q = svc.commands
    chan.online = False

    def stored() -> list[tuple[str, str]]:
        with sqlite3.connect(q.db) as c:
            return c.execute("SELECT state, payload FROM commands ORDER BY created").fetchall()

    done = await q.send("calendar.write", {"title": "Dentist"}, timeout=1, persist=True)
    assert q.ack(done.id, {"ok": True})
    q.pending()
    assert [s for s, _ in stored()] == ["acked"]  # fresh: kept
    clock.t += q.ttl_s + 1
    waiting = await q.send("calendar.write", {"title": "Still waiting"}, timeout=1, persist=True)
    assert [c["id"] for c in q.pending()] == [waiting.id]
    assert stored() == [("pending", '{"title": "Still waiting"}')]  # the old acked row is gone
    clock.t += q.ttl_s + 1
    assert q.pending() == [] and stored() == []  # expired ones go too
    assert not q.ack(waiting.id, {"ok": True})  # a late answer: unknown or expired


# --- calendar writes by phone ----------------------------------------------------------------------


async def test_calendar_add_goes_through_confirm_and_queue(rig, clock):
    svc, chan, _ = rig
    svc.phone.sync(payload(clock))
    src = svc.source
    asked = []

    async def no(summary):
        asked.append(summary)
        return False

    args = {"title": "Dentist", "start": f"{day(clock, 1).date()} 14:00"}
    assert "declined" in await caltools.calendar_add(src, args, no)
    assert not chan.sent and asked and "Dentist" in asked[0]

    async def yes(summary):
        return True

    # phone acks -> done
    t = asyncio.create_task(caltools.calendar_add(src, args, yes))
    ev = await answer(chan, svc.commands, {"ok": True})
    assert ev["payload"]["op"] == "create" and ev["payload"]["calendar_id"] == "c1"
    assert "Added" in await t
    # no answer -> queued text
    out = await caltools.calendar_add(src, args, yes)
    assert out == QUEUED_TEXT.format(done="added")
    # delete + update use the stored event
    assert "queued" in (await caltools.calendar_delete(src, {"id": "e1"}, yes)).lower()
    assert "Error" in await caltools.calendar_delete(src, {"id": "nope"}, yes)
    assert "queued" in (await caltools.calendar_update(src, {"id": "e1", "title": "New"}, yes)).lower()
    # without confirm callback nothing is sent
    n = len(chan.sent)
    assert "Not done yet" in await caltools.calendar_add(src, args, None)
    assert len(chan.sent) == n


async def test_calendar_write_with_google_source_uses_google(rig, clock):
    svc, _, _ = rig
    svc.source.google = FakeGoogle(ok=True)
    svc.source.provider = "google"
    called = []

    async def fake_resolve(name):
        called.append(name)
        raise CalendarError("stop here")

    svc.source.google.resolve = fake_resolve
    out = await caltools.calendar_add(svc.source, {"title": "x", "start": "2026-12-20 10:00"}, None)
    assert called and "stop here" in out


# --- contacts + media tools ------------------------------------------------------------------------


async def test_contact_lookup_asks_phone_and_stores_nothing(rig):
    svc, chan, _ = rig
    assert "not connected" in await ctools.contact_lookup(svc, "Sam")
    svc.save("contacts", {"enabled": True})
    t = asyncio.create_task(ctools.contact_lookup(svc, "Sam"))
    ev = await answer(
        chan, svc.commands, {"ok": True, "contacts": [{"name": "Sam Doe", "phones": ["+49 1"]}]}
    )
    assert ev["type"] == "contacts.lookup" and ev["payload"] == {"name": "Sam"}
    text = await t
    assert "Sam Doe" in text and "+49 1" in text
    assert svc.commands.pending() == []
    assert await ctools.contact_lookup(svc, "Sam") == "Phone not reachable."  # no answer


async def test_media_tools(rig):
    svc, chan, _ = rig
    svc.save("music", {"enabled": True})
    assert "Error" in await ctools.media_control(svc, "explode")
    t = asyncio.create_task(ctools.media_control(svc, "pause"))
    ev = await answer(chan, svc.commands, {"ok": True})
    assert ev["type"] == "media.control" and ev["payload"] == {"action": "pause"}
    assert "Done" in await t
    chan.sent.clear()
    t = asyncio.create_task(ctools.media_now_playing(svc))
    await answer(chan, svc.commands, {"ok": True, "title": "Song", "artist": "Band", "playing": True})
    assert await t == "Playing: Song by Band"
    assert await ctools.media_now_playing(svc) == "Phone not reachable."
    assert "saved" in ctools.media_alias(svc, "Focus", "https://open.spotify.com/playlist/AbC123?si=x", False)
    assert svc.store.aliases() == {"focus": "spotify:playlist:AbC123"}
    chan.sent.clear()
    t = asyncio.create_task(ctools.media_play(svc, "focus"))
    ev = await answer(chan, svc.commands, {"ok": True})
    assert ev["type"] == "media.open" and ev["payload"] == {"uri": "spotify:playlist:AbC123"}
    assert "Opened" in await t
    assert "Error" in await ctools.media_play(svc, "unknown")
    assert "removed" in ctools.media_alias(svc, "focus", "", True)
    svc.save("music", {"enabled": False})
    assert "not connected" in await ctools.media_control(svc, "play")


# --- home --------------------------------------------------------------------------------------------


async def test_set_home_overrides_config(rig, tmp_path):
    svc, _, settings = rig

    async def nearest(lat, lon):
        return ("de:05315:18235", "Alexanderplatz")

    svc.nearest_stop = nearest
    out = await svc.set_home({"lat": 51.5, "lon": 7.1, "label": "Flat"})
    assert out["transit_stop"] == {"id": "de:05315:18235", "name": "Alexanderplatz"}
    assert settings.routines.weather.lat == 51.5 and settings.warnings.lon == 7.1
    assert settings.transit.home_stop_id == "de:05315:18235"
    fresh = Settings(data_dir=tmp_path)
    assert apply_home_override(fresh) and fresh.routines.weather.city == "Flat"
    with pytest.raises(ValueError):
        await svc.set_home({"lat": 99, "lon": 1})
    async with client(svc) as c:
        st = (await c.get("/api/v1/connections")).json()["connections"]["home"]
        assert st["state"] == "on" and st["settings"]["label"] == "Flat"
        await c.delete("/api/v1/connections/home")
    assert not apply_home_override(Settings(data_dir=tmp_path))


async def test_post_home_with_coordinates_routes_to_set_home(tmp_path):
    from fastapi import FastAPI

    from personal_claude_assistant.app_api.api import app_api_router
    from personal_claude_assistant.app_api.devices import DeviceStore
    from personal_claude_assistant.channels.app_ch import AppChannel
    from personal_claude_assistant.channels.app_log import AppLog

    log = AppLog(tmp_path / "app.db")
    ch, devices = AppChannel(log, "42"), DeviceStore(tmp_path / "app.db")
    code, _ = devices.new_code("42")
    token, _ = devices.redeem(code, "Pixel")
    got = []

    async def set_home(data):
        got.append(data)
        return {"ok": True}

    app = FastAPI()
    app.include_router(app_api_router(ch, devices, set_home=set_home))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        h = {"Authorization": f"Bearer {token}"}
        r = await c.post("/api/v1/home", json={"lat": 1, "lon": 2, "label": "x"}, headers=h)
        assert r.json() == {"ok": True} and got
        assert (
            await c.post("/api/v1/home", json={"action": "scene", "id": "s"}, headers=h)
        ).status_code == 404
    log.close()
    devices.close()


# --- Hue pairing ---------------------------------------------------------------------------------------


async def test_hue_pairing_polls_until_button(tmp_path):
    calls = []

    async def post(host, body):
        calls.append((host, body))
        if len(calls) < 3:
            return [{"error": {"type": 101, "description": "link button not pressed"}}]
        return [{"success": {"username": "u1", "clientkey": "k1"}}]

    creds = tmp_path / "hue" / "credentials.json"
    p = HuePairing(creds, _noop_discover, post, sleep=_nosleep)
    assert (await p.start())["state"] == "searching"
    await p.wait()
    assert p.status()["state"] == "paired" and len(calls) == 3
    assert calls[0][1] == {"devicetype": "jarvis#phone", "generateclientkey": True}
    assert json.loads(creds.read_text()) == {"username": "u1", "clientkey": "k1"}
    assert oct(creds.stat().st_mode & 0o777) == "0o600"
    from personal_claude_assistant.smarthome.hue import load_credentials

    assert load_credentials(creds).username == "u1"


async def test_hue_pairing_times_out_and_no_bridge(tmp_path):
    now = [0.0]

    async def sleep(s):
        now[0] += s

    p = HuePairing(
        tmp_path / "c.json", _noop_discover, _noop_post, seconds=6, poll=2, sleep=sleep, clock=lambda: now[0]
    )
    await p.start()
    await p.wait()
    assert p.status()["state"] == "timeout" and not (tmp_path / "c.json").exists()

    async def none():
        return None

    q = HuePairing(tmp_path / "d.json", none, _noop_post, sleep=_nosleep)
    await q.start()
    await q.wait()
    assert q.status()["state"] == "failed"


async def test_hue_endpoints(rig):
    svc, _, _ = rig
    async with client(svc) as c:
        assert (await c.post("/api/v1/home/hue/pair")).json()["state"] == "searching"
        await svc.hue.wait()
        assert (await c.get("/api/v1/home/hue/pair")).json()["state"] in ("timeout", "waiting_button")
    await svc.hue.close()


# --- mail ----------------------------------------------------------------------------------------------


async def test_mail_login_tested_and_password_never_returned(rig, tmp_path, monkeypatch, caplog):
    svc, _, _ = rig
    tested = []

    def fake_test(host, port, user, pw):
        tested.append((host, port, user))
        if pw == "bad":
            raise ConnectionError("nope")

    svc.mail_test = fake_test
    stored = {}
    monkeypatch.setattr(mailmod, "store_password", lambda d, u, p: stored.update({u: p}) or "file")
    monkeypatch.setattr(mailmod, "load_password", lambda d, u: stored.get(u))
    monkeypatch.setattr(mailmod, "delete_password", lambda d, u: stored.pop(u, None))
    async with client(svc) as c:
        body = {"provider": "gmx", "user": "alex@example.com", "app_password": "s3cret"}
        r = await c.post("/api/v1/connections/mail", json=body)
        assert r.status_code == 200 and "s3cret" not in r.text
        assert tested == [("imap.gmx.net", 993, "alex@example.com")]
        got = await c.get("/api/v1/connections/mail")
        assert got.json() == {"provider": "gmx", "connected": True}
        assert "s3cret" not in (await c.get("/api/v1/connections")).text
        assert "s3cret" not in caplog.text
        bad = await c.post("/api/v1/connections/mail", json={**body, "app_password": "bad"})
        assert bad.status_code == 400 and "bad" not in bad.text
        assert (await c.post("/api/v1/connections/mail", json={**body, "provider": "x"})).status_code == 400
        other = {
            "provider": "other",
            "user": "u",
            "app_password": "p",
            "host": "imap.example.org",
            "port": 143,
        }
        assert (await c.post("/api/v1/connections/mail", json=other)).status_code == 200
        assert (await c.post("/api/v1/connections/mail", json={**other, "host": ""})).status_code == 400
        await c.delete("/api/v1/connections/mail")
        assert (await c.get("/api/v1/connections/mail")).json() == {"provider": None, "connected": False}
    assert stored == {"alex@example.com": "s3cret"}  # only the failed/other user's entry was removed


def test_mail_password_file_fallback(tmp_path, monkeypatch):
    import sys

    monkeypatch.setitem(sys.modules, "keyring", None)  # import fails -> 0600 file
    assert mailmod.store_password(tmp_path, "alex@example.com", "pw") == "file"
    f = tmp_path / mailmod.FILE
    assert oct(f.stat().st_mode & 0o777) == "0o600"
    assert mailmod.load_password(tmp_path, "alex@example.com") == "pw"
    assert mailmod.load_password(tmp_path, "sam@example.com") is None
    mailmod.delete_password(tmp_path, "alex@example.com")
    assert not f.exists()


# --- keyless driving -----------------------------------------------------------------------------------


async def test_keyless_route_sends_only_a_coarse_start_and_end():
    """The public route server gets the block (3 decimals, about 100 m), not the front door."""
    seen = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(req.url.path)
        return httpx.Response(200, json={"routes": [{"duration": 600, "distance": 5000}]})

    c = KeylessDrivingClient(transport=httpx.MockTransport(handler))
    await c.route((51.123456, 7.654321), (51.987654, 7.012345))
    assert seen == ["/route/v1/driving/7.654,51.123;7.012,51.988"]
    await c.route((51.1231, 7.6541), (51.9879, 7.0119))  # a few metres away: same request, from the cache
    assert len(seen) == 1


async def test_keyless_driving_estimate_marks_no_traffic():
    seen = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(str(req.url))
        if "route/v1" in req.url.path:
            return httpx.Response(200, json={"routes": [{"duration": 1200, "distance": 15000}]})
        return httpx.Response(200, json=[{"display_name": "Somewhere", "lat": "51.0", "lon": "7.0"}])

    mon_rush = datetime(2026, 12, 14, 8, 0, tzinfo=TZ)
    mon_calm = datetime(2026, 12, 14, 11, 0, tzinfo=TZ)
    c = KeylessDrivingClient(
        transport=httpx.MockTransport(handler), now=lambda: mon_rush, rush_margin_percent=25
    )
    spot = await c.geocode("Somewhere")
    assert (spot.lat, spot.lon) == (51.0, 7.0)
    r = await c.route((51.1, 7.1), (spot.lat, spot.lon))
    assert r.travel_s == 1500 and r.delay_s == 300 and r.live_traffic is False
    assert "no live traffic" in route_text(r) and "router.project-osrm.org" in seen[-1]
    calm = KeylessDrivingClient(transport=httpx.MockTransport(handler), now=lambda: mon_calm)
    r2 = await calm.route((51.1, 7.1), (51.0, 7.0))
    assert r2.travel_s == 1200 and "estimate, no live traffic" in route_text(r2)
    assert rush_factor(datetime(2026, 12, 13, 8, 0, tzinfo=TZ), 25) == 1.0  # Sunday
    arrive = datetime(2026, 12, 14, 18, 0, tzinfo=TZ)
    r3 = await calm.route((51.1, 7.1), (51.0, 7.0), arrive)
    assert r3.arrival == arrive and r3.departure == arrive - timedelta(seconds=r3.travel_s)


def test_make_driving_picks_keyless_without_key(tmp_path, monkeypatch):
    from personal_claude_assistant.driving.client import DrivingClient
    from personal_claude_assistant.wiring.services import _make_driving

    s = Settings(data_dir=tmp_path)
    s.driving.enabled = True
    monkeypatch.delenv("TOMTOM_API_KEY", raising=False)
    assert isinstance(_make_driving(s).client, KeylessDrivingClient)
    monkeypatch.setenv("TOMTOM_API_KEY", "k")
    assert isinstance(_make_driving(s).client, DrivingClient)


# --- doctor + registry -----------------------------------------------------------------------------------


async def test_doctor_check_phone_calendar(rig, clock):
    from personal_claude_assistant.connections.feature import ConnectionsFeature

    svc, _, _ = rig
    f = ConnectionsFeature()
    f.svc = svc
    check = f.doctor_checks()["Phone calendar: last sync"]
    assert (await check()).ok
    svc.phone.sync(payload(clock))
    assert (await check()).ok
    clock.t += 7 * 3600
    c = await check()
    assert not c.ok and "7.0 h" in c.detail


async def test_disconnect_health_and_location_delete_stored_data(rig, tmp_path):
    import sqlite3

    from personal_claude_assistant.health import ARCHIVE_FILE
    from personal_claude_assistant.health.archive import HealthArchive
    from personal_claude_assistant.location.store import LocationStore

    svc, _, _ = rig
    ha = HealthArchive(tmp_path / ARCHIVE_FILE)
    ha.upsert_spo2([(1700000000, 96.0)], "app")
    ls = LocationStore(tmp_path / "state.db")
    db = sqlite3.connect(tmp_path / "state.db")
    db.execute("INSERT INTO locations(ts, lat, lon) VALUES (1, 52.5, 13.4)")
    db.execute("INSERT INTO location_events VALUES (1, 'enter', 'home', 'app')")
    db.commit()
    async with client(svc) as c:
        r = await c.delete("/api/v1/connections/health")
        assert "health data" in r.json()["deleted"]
        r = await c.delete("/api/v1/connections/location")
        assert "location history" in r.json()["deleted"]
    assert ha._db.execute("SELECT COUNT(*) FROM spo2").fetchone()[0] == 0
    assert db.execute("SELECT COUNT(*) FROM locations").fetchone()[0] == 0
    assert db.execute("SELECT COUNT(*) FROM location_events").fetchone()[0] == 0
    db.close(), ha.close(), ls.close()


def test_admin_pause_keeps_settings_and_takes_nothing_in(rig, clock):
    from personal_claude_assistant.connections.phone_calendar import SyncError

    svc, _, _ = rig
    svc.save("contacts", {"enabled": True})
    svc.sync_calendar(payload(clock))
    assert svc.pause("contacts")["state"] == "paused" and svc.pause("calendar")["state"] == "paused"
    assert svc.status_of("contacts")["settings"] == {"enabled": True} and not svc.enabled("contacts")
    with pytest.raises(SyncError):
        svc.sync_calendar(payload(clock))
    svc.touch("music", "x")  # not paused: recorded
    svc.pause("music")
    svc.touch("music", "ignored")
    assert svc.store.last("music")["summary"] == "x"
    assert svc.resume("contacts")["state"] == "on" and svc.enabled("contacts")
    assert svc.status()["connections"]["calendar"]["state"] == "paused"
    with pytest.raises(KeyError):
        svc.pause("nope")
