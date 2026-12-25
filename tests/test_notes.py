"""Notes + journal: add/search/pin, #tags, the evening prompt and its answer, the fast path, the API."""

from datetime import UTC, datetime, timedelta

import httpx
import pytest
from fastapi import FastAPI

from personal_claude_assistant.app_api.api import app_api_router
from personal_claude_assistant.app_api.devices import DeviceStore
from personal_claude_assistant.channels.app_ch import AppChannel
from personal_claude_assistant.channels.app_log import AppLog
from personal_claude_assistant.core.interfaces import IncomingMessage
from personal_claude_assistant.fastpath.service import FastPath
from personal_claude_assistant.notes.commands import journal_command, note_command, notes_command
from personal_claude_assistant.notes.feature import NotesFeature
from personal_claude_assistant.notes.service import NotesService
from personal_claude_assistant.notes.store import NotesStore, extract_tags
from personal_claude_assistant.notes.tools import create_notes_server

UTC = UTC


class Clock:
    def __init__(self, h=10, m=0):
        self.t = datetime(2026, 3, 4, h, m, tzinfo=UTC)

    def __call__(self):
        return self.t


def make(tmp_path, clock=None, **kw):
    posts = []

    async def post(text, title):
        posts.append((text, title))

    svc = NotesService(NotesStore(tmp_path / "notes.db"), post, clock=clock or Clock(), **kw)
    return svc, posts


def msg(text):
    return IncomingMessage("app", "c", "u", text)


def test_tags_and_add_search_pin(tmp_path):
    svc, _ = make(tmp_path)
    assert extract_tags("gift for Sam #Ideas and #ideas #x-1 a#b") == ["ideas", "x-1"]
    a = svc.add("Buy a pottery course for Sam #ideas")
    b = svc.add("Call the dentist about Müller")
    assert a.tags == ["ideas"]
    assert [n.id for n in svc.search("pottery")] == [a.id]
    assert [n.id for n in svc.search("pott")] == [a.id]  # prefix
    assert [n.id for n in svc.search("ideas")] == [a.id]  # tags are indexed
    assert svc.search("müller")[0].id == b.id
    assert svc.search('"; DROP -- ') == []  # hostile input is just words
    assert [n.id for n in svc.store.list()] == [b.id, a.id]
    assert svc.store.pin(a.id, True)
    assert [n.id for n in svc.store.list()] == [a.id, b.id]  # pinned first
    assert [n.id for n in svc.store.list(tag="#ideas")] == [a.id]
    assert svc.store.delete(a.id) and svc.search("pottery") == [] and not svc.store.delete(a.id)


def test_search_covers_journal_and_survives_reopen(tmp_path):
    svc, _ = make(tmp_path)
    svc.journal_add("Long walk by the river")
    svc.add("river cleanup on Saturday")
    assert sorted(n.kind for n in svc.search("river")) == ["journal", "note"]
    svc.store.close()
    assert len(NotesStore(tmp_path / "notes.db").search("river")) == 2


def test_journal_one_entry_per_day_appends(tmp_path):
    svc, _ = make(tmp_path)
    svc.journal_add("first")
    svc.journal_add("second")
    assert svc.store.journal("2026-03-04").text == "first\nsecond"
    assert len(svc.store.journal_days()) == 1
    svc.store.journal_set("2026-03-04", "replaced", 1.0, append=False)
    assert [n.text for n in svc.search("replaced")] == ["replaced"] and svc.search("second") == []


async def test_prompt_once_at_time_then_answer(tmp_path):
    clock = Clock(20, 30)
    svc, posts = make(tmp_path, clock, journal_enabled=True, journal_time="21:00")
    assert not await svc.check() and posts == []  # too early
    clock.t = clock.t.replace(hour=21, minute=5)
    assert await svc.check() and len(posts) == 1
    assert not await svc.check() and len(posts) == 1  # only once a day
    assert await svc.intercept(msg("/help")) is None and svc.pending()  # commands are not answers
    assert await svc.intercept(msg("Good day, finished the report")) == "Saved to your journal."
    assert svc.store.journal("2026-03-04").text == "Good day, finished the report"
    assert await svc.intercept(msg("what's the weather")) is None  # one-shot
    clock.t += timedelta(days=1)
    assert await svc.check() and len(posts) == 2


async def test_prompt_skips_existing_entry_window_expiry_and_skip_word(tmp_path):
    clock = Clock(21, 30)
    svc, posts = make(tmp_path, clock, journal_enabled=True, window_hours=1)
    svc.journal_add("already wrote")
    assert not await svc.check() and posts == []
    clock.t += timedelta(days=1)
    assert await svc.check()
    clock.t += timedelta(hours=2)
    assert await svc.intercept(msg("late")) is None  # window over
    clock.t += timedelta(days=1)
    assert await svc.check()
    assert await svc.intercept(msg("skip")) == "OK, no entry today."
    assert svc.store.journal("2026-03-07") is None


async def test_prompt_off_by_default(tmp_path):
    svc, posts = make(tmp_path, Clock(23, 0))
    assert not await svc.check() and posts == []
    assert NotesFeature().intercepts() == []


async def test_fastpath_note_prefix(tmp_path):
    svc, _ = make(tmp_path)
    fp = FastPath({"notes"}, notes=svc)
    out = await fp.handle(msg("note: pick up parcel #errands"))
    assert "Noted (#1)" in out and svc.store.list()[0].tags == ["errands"]
    out = await fp.handle(msg("Notiere: Zahnarzt anrufen"))
    assert "Notiert" in out and len(svc.store.list()) == 2
    assert await fp.handle(msg("note to self, remember milk")) is None  # no plain prefix
    assert await fp.handle(msg("note:")) is None
    assert await FastPath({"notes"}).handle(msg("note: x")) is None  # no notes service: intent off


async def test_commands_and_tools(tmp_path):
    svc, _ = make(tmp_path)
    assert "Saved note #1" in await note_command(svc)(None, "milk #shop")
    assert "milk" in await note_command(svc)(None, "")
    assert "milk" in await notes_command(svc)(None, "milk")
    assert "Nothing found" in await notes_command(svc)(None, "zebra")
    assert "Saved to your journal" in await journal_command(svc)(None, "fine day")
    assert "fine day" in await journal_command(svc)(None, "")
    server, names = create_notes_server(svc)
    assert server is not None and len(names) == 3


@pytest.fixture
def parts(tmp_path):
    log = AppLog(tmp_path / "app.db", keep_events=20)
    ch = AppChannel(log, "42")
    devices = DeviceStore(tmp_path / "app.db")
    yield ch, devices
    log.close()
    devices.close()


def client(parts, svc) -> httpx.AsyncClient:
    ch, devices = parts
    app = FastAPI()
    feat = NotesFeature()
    feat.svc = svc
    routes = [feat.api_routes] if svc is not None else []
    flags = {"notes": True} if svc is not None else {}
    app.include_router(app_api_router(ch, devices, features=flags, extra_routes=routes))
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")


async def test_api(parts, tmp_path):
    ch, devices = parts
    svc, _ = make(tmp_path)
    code, _ = devices.new_code("42")
    token, _ = devices.redeem(code, "Pixel")
    auth = {"Authorization": f"Bearer {token}"}
    async with client(parts, svc) as c:
        assert (await c.get("/api/v1/notes")).status_code == 401
        assert (await c.post("/api/v1/notes", headers=auth, json={"text": " "})).status_code == 400
        r = await c.post("/api/v1/notes", headers=auth, json={"text": "tent list #camping"})
        nid = r.json()["note"]["id"]
        await c.post("/api/v1/notes", headers=auth, json={"text": "other"})
        r = await c.post(f"/api/v1/notes/{nid}/pin", headers=auth, json={"pinned": True})
        assert r.json()["note"]["pinned"] is True
        rows = (await c.get("/api/v1/notes", headers=auth)).json()["notes"]
        assert [n["text"] for n in rows] == ["tent list #camping", "other"]
        assert len((await c.get("/api/v1/notes?tag=camping", headers=auth)).json()["notes"]) == 1
        assert len((await c.get("/api/v1/notes?q=tent", headers=auth)).json()["notes"]) == 1
        assert (await c.post("/api/v1/notes/99/pin", headers=auth, json={})).status_code == 404
        r = await c.patch(f"/api/v1/notes/{nid}", headers=auth, json={"text": "tent list #hiking"})
        assert r.json()["note"]["tags"] == ["hiking"]
        assert len((await c.get("/api/v1/notes?tag=camping", headers=auth)).json()["notes"]) == 0
        assert len((await c.get("/api/v1/notes?q=hiking", headers=auth)).json()["notes"]) == 1
        assert (await c.patch("/api/v1/notes/99", headers=auth, json={"text": "x"})).status_code == 404
        assert (await c.patch(f"/api/v1/notes/{nid}", headers=auth, json={"text": " "})).status_code == 400
        r = await c.put("/api/v1/journal/2026-03-01", headers=auth, json={"text": "quiet sunday"})
        assert r.json()["entry"]["kind"] == "journal"

        async def put(**body):
            r = await c.put("/api/v1/journal/2026-03-02", headers=auth, json=body)
            return r.json()["entry"]["text"]

        assert await put(text="one", base="") == "one"
        assert await put(text="one, more", base="one") == "one, more"
        assert await put(text="offline", base="one") == "one, more\noffline"  # changed elsewhere: both stay
        assert await put(text="offline", base="one") == "one, more\noffline"  # a retry adds nothing
        assert await put(text="older app") == "older app"
        # the phone does not know whether "older app" arrived: both texts count as replaced
        assert await put(text="older app, edited", base=["one", "older app"]) == "older app, edited"
        assert (await c.put("/api/v1/journal/bad", headers=auth, json={"text": "x"})).status_code == 400
        days = (await c.get("/api/v1/journal", headers=auth)).json()["days"]
        assert [d["day"] for d in days] == ["2026-03-02", "2026-03-01"]
        res = (await c.get("/api/v1/notes/search?q=sunday", headers=auth)).json()["results"]
        assert [x["kind"] for x in res] == ["journal"]
        assert (await c.delete(f"/api/v1/notes/{nid}", headers=auth)).json()["ok"] is True
        assert (await c.delete(f"/api/v1/notes/{nid}", headers=auth)).status_code == 404
        assert (await c.get("/api/v1/status", headers=auth)).json()["features"]["notes"] is True
    async with client(parts, None) as c:
        assert (await c.get("/api/v1/notes", headers=auth)).status_code == 404


async def test_note_add_client_id_dedupes(parts, tmp_path):
    ch, devices = parts
    svc, _ = make(tmp_path)
    code, _ = devices.new_code("42")
    token, _ = devices.redeem(code, "Pixel")
    auth = {"Authorization": f"Bearer {token}"}
    async with client(parts, svc) as c:
        body = {"text": "offline thought", "client_id": "q-1"}
        a = (await c.post("/api/v1/notes", headers=auth, json=body)).json()
        b = (await c.post("/api/v1/notes", headers=auth, json=body)).json()
        assert b["duplicate"] is True and b["note"]["id"] == a["note"]["id"]
        assert len((await c.get("/api/v1/notes", headers=auth)).json()["notes"]) == 1
