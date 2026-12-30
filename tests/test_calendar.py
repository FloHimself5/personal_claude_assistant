"""Google Calendar: client over a fake REST API (httpx.MockTransport), format, tools, collector, /calendar."""

import json
import stat
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import httpx
import pytest

from personal_claude_assistant.calendar_g import auth
from personal_claude_assistant.calendar_g.auth import CalendarAuthError, TokenProvider, save_token
from personal_claude_assistant.calendar_g.client import CalendarError, GoogleCalendarClient
from personal_claude_assistant.calendar_g.format import agenda, day_lines
from personal_claude_assistant.config import load_settings
from personal_claude_assistant.routines.collectors import collect
from personal_claude_assistant.tools import calendar as tools

TZ = ZoneInfo("Europe/Berlin")
DAY = date(2026, 3, 10)
ALLDAY_END = {"date": "2026-03-11"}


class FakeTokens:
    def __init__(self, ok: bool = True):
        self.ok = ok

    def available(self) -> bool:
        return self.ok

    async def token(self) -> str:
        if not self.ok:
            raise CalendarAuthError("not authorized")
        return "tok"


class FakeGoogle:
    """Minimal Calendar v3: calendarList, events list/get/insert/patch/delete."""

    def __init__(self):
        self.calls: list[tuple[str, str]] = []
        self.bodies: list[dict] = []
        self.cals = [
            {"id": "me@example.com", "summary": "me@example.com", "summaryOverride": "Me", "primary": True},
            {"id": "work@group", "summary": "Work", "selected": True},
            {"id": "hidden@group", "summary": "Hidden"},
        ]
        self.events: dict[str, list[dict]] = {
            "me@example.com": [
                {
                    "id": "ev1",
                    "summary": "Dentist",
                    "start": {"dateTime": "2026-03-10T09:00:00+01:00"},
                    "end": {"dateTime": "2026-03-10T10:00:00+01:00"},
                    "location": "Main St",
                },
                {"id": "gone", "status": "cancelled", "start": {"date": "2026-03-10"}, "end": {}},
            ],
            "work@group": [
                {"id": "ev2", "summary": "Holiday", "start": {"date": "2026-03-10"}, "end": ALLDAY_END},
                {
                    "id": "ev3",
                    "summary": "Standup",
                    "start": {"dateTime": "2026-03-10T07:30:00Z"},
                    "end": {"dateTime": "2026-03-10T07:45:00Z"},
                },
            ],
            "hidden@group": [
                {"id": "h1", "summary": "Secret", "start": {"date": "2026-03-10"}, "end": ALLDAY_END}
            ],
        }

    def handler(self, req: httpx.Request) -> httpx.Response:
        assert req.headers["Authorization"] == "Bearer tok"
        path = req.url.path.removeprefix("/calendar/v3")
        self.calls.append((req.method, path))
        if path == "/users/me/calendarList":
            return httpx.Response(200, json={"items": self.cals})
        parts = path.split("/")  # ['', 'calendars', cal, 'events', (id)]
        cal = parts[2].replace("@", "@")
        evs = self.events.setdefault(cal, [])
        if len(parts) == 4 and req.method == "GET":
            return httpx.Response(200, json={"items": evs})
        if len(parts) == 4 and req.method == "POST":
            body = json.loads(req.content)
            self.bodies.append(body)
            ev = {"id": "new1", **body}
            evs.append(ev)
            return httpx.Response(200, json=ev)
        ev = next((e for e in evs if e["id"] == parts[4]), None)
        if ev is None:
            return httpx.Response(404, json={"error": {"message": "Not Found"}})
        if req.method == "GET":
            return httpx.Response(200, json=ev)
        if req.method == "PATCH":
            body = json.loads(req.content)
            self.bodies.append(body)
            ev.update(body)
            return httpx.Response(200, json=ev)
        if req.method == "DELETE":
            evs.remove(ev)
            return httpx.Response(204)
        return httpx.Response(405)


@pytest.fixture
def google():
    return FakeGoogle()


def make_client(google, calendars=None, ok=True) -> GoogleCalendarClient:
    return GoogleCalendarClient(FakeTokens(ok), calendars, TZ, httpx.MockTransport(google.handler))


# --- client + format ---------------------------------------------------------------------------


async def test_transport_error_becomes_calendar_error(google):
    def boom(req):
        raise httpx.ConnectTimeout("handshake timed out")

    c = GoogleCalendarClient(FakeTokens(True), None, TZ, httpx.MockTransport(boom))
    with pytest.raises(CalendarError, match="unreachable: ConnectTimeout"):
        await c.day(DAY)


async def test_day_merges_selected_calendars_sorted_all_day_first(google):
    c = make_client(google)
    events = await c.day(DAY)
    assert [e.id for e in events] == ["ev2", "ev3", "ev1"]  # hidden + cancelled skipped
    assert events[1].start == datetime(2026, 3, 10, 8, 30, tzinfo=TZ)  # UTC -> Berlin
    assert day_lines(events, DAY) == [
        "all day Holiday (Work)",
        "08:30–08:45 Standup (Work)",
        "09:00–10:00 Dentist (Me)",
    ]
    n = len(google.calls)
    await c.day(DAY)
    assert len(google.calls) == n  # cached


async def test_callers_asking_at_the_same_time_share_one_listing(google):
    import asyncio

    c = make_client(google)
    a, b, other = await asyncio.gather(c.day(DAY), c.day(DAY), c.day(DAY + timedelta(days=1)))
    assert a is b and [e.id for e in a] == ["ev2", "ev3", "ev1"]
    lists = [p for m, p in google.calls if m == "GET" and p.endswith("/events")]
    assert len(lists) == 4  # two calendars x two different days, not x three callers
    assert c._inflight == {}


async def test_listing_fetched_before_a_change_is_not_kept(google):
    import asyncio

    c = make_client(google)
    await c.calendar_list()
    task = asyncio.ensure_future(c.day(DAY))
    await asyncio.sleep(0)  # the listing is on its way
    assert len(c._inflight) == 1
    c._changed()  # what create/update/delete call
    await task
    assert c._cache == {}  # older than the change: the next caller asks again
    n = len(google.calls)
    await c.day(DAY)
    assert len(google.calls) == n + 2 and len(c._cache) == 1


async def test_failed_listing_reaches_every_caller_and_is_not_kept(google):
    import asyncio

    c = make_client(google, ok=False)
    results = await asyncio.gather(c.day(DAY), c.day(DAY), return_exceptions=True)
    assert all(isinstance(r, Exception) for r in results)
    assert c._inflight == {} and c._cache == {}


async def test_expired_listings_leave_the_cache(google, monkeypatch):
    from personal_claude_assistant.calendar_g import client as client_mod

    t = {"now": 1000.0}
    monkeypatch.setattr(client_mod.time, "monotonic", lambda: t["now"])
    c = make_client(google)
    await c.day(DAY)
    t["now"] += client_mod.CACHE_SECONDS + 1
    await c.day(DAY + timedelta(days=1))
    assert len(c._cache) == 1  # yesterday's range is gone, not kept for the life of the process


async def test_calendar_named_after_its_account_shows_no_address(google):
    from personal_claude_assistant.calendar_g.client import display_name

    del google.cals[0]["summaryOverride"]  # never renamed: Google uses the account address
    google.cals.append({"id": "pat@example.org", "summary": "pat@example.org", "selected": True})
    google.events["pat@example.org"] = []
    c = make_client(google)
    lines = day_lines(await c.day(DAY), DAY)
    assert "09:00–10:00 Dentist (primary)" in lines and "@" not in "".join(lines)
    assert [x.name for x in await c.calendar_list()] == ["primary", "Work", "Hidden", "pat"]
    assert (await c.resolve("me@example.com")).primary  # the id still finds it
    assert (await c.resolve("primary")).id == "me@example.com"
    assert (await c.resolve("pat")).id == "pat@example.org"
    with pytest.raises(CalendarError) as e:
        await c.resolve("nope")
    assert "@" not in str(e.value)
    assert display_name("Team @ work") == "Team @ work" and display_name("Family") == "Family"
    assert display_name("work@group") == "work@group"  # not an address


async def test_configured_calendars_only(google):
    c = make_client(google, ["hidden@group"])
    assert [e.title for e in await c.day(DAY)] == ["Secret"]


def test_agenda_multi_day_and_ids(google):
    from personal_claude_assistant.calendar_g.client import Event

    trip = Event("t1", "c", "Me", "Trip", date(2026, 3, 9), date(2026, 3, 12))
    late = Event(
        "t2", "c", "Me", "Party", datetime(2026, 3, 10, 22, tzinfo=TZ), datetime(2026, 3, 11, 1, tzinfo=TZ)
    )
    text = agenda([trip, late], date(2026, 3, 10), date(2026, 3, 11), ids=True)
    assert text.splitlines() == [
        "Tue 10.03.",
        "  all day until 11.03. Trip (Me) [t1]",
        "  22:00–… Party (Me) [t2]",
        "Wed 11.03.",
        "  all day until 11.03. Trip (Me) [t1]",
        "  …–01:00 Party (Me) [t2]",
    ]
    assert agenda([], DAY, DAY) == "No events."


# --- tools -------------------------------------------------------------------------------------


async def test_tool_list(google):
    out = await tools.calendar_list(make_client(google), {"start": "2026-03-10"})
    assert "09:00–10:00 Dentist (Me) @ Main St [ev1]" in out
    bad = await tools.calendar_list(make_client(google), {"start": "2026-03-10", "end": "2026-01-01"})
    assert bad.startswith("Error")


async def test_add_two_step_without_buttons(google):
    c = make_client(google)
    args = {"title": "Lunch", "start": "2026-03-11 12:00", "end": "13:30", "calendar": "work"}
    out = await tools.calendar_add(c, args, None)
    assert out.startswith("Not done yet") and "Lunch" in out and "confirm=true" in out
    assert not any(m == "POST" for m, _ in google.calls)
    out = await tools.calendar_add(c, {**args, "confirm": True}, None)
    assert out == "Added [new1]."
    assert google.bodies[-1] == {
        "summary": "Lunch",
        "start": {"dateTime": "2026-03-11T12:00:00+01:00"},
        "end": {"dateTime": "2026-03-11T13:30:00+01:00"},
    }
    assert ("POST", "/calendars/work@group/events") in google.calls


async def test_add_all_day_with_button_confirm(google):
    asked: list[str] = []

    async def yes(summary):
        asked.append(summary)
        return True

    out = await tools.calendar_add(make_client(google), {"title": "Off", "start": "2026-03-12"}, yes)
    assert out == "Added [new1]." and "Off" in asked[0]
    body = google.bodies[-1]
    assert body["start"] == {"date": "2026-03-12"} and body["end"] == {"date": "2026-03-13"}
    assert ("POST", "/calendars/me@example.com/events") in google.calls  # primary by default


async def test_declined_or_unanswered_writes_nothing(google):
    async def no(summary):
        return False

    async def silent(summary):
        return None

    c = make_client(google)
    assert "declined" in await tools.calendar_delete(c, {"id": "ev1"}, no)
    assert "No answer" in await tools.calendar_delete(c, {"id": "ev1"}, silent)
    assert not any(m == "DELETE" for m, _ in google.calls)


async def test_update_keeps_duration_and_delete_uses_listed_calendar(google):
    async def yes(summary):
        return True

    c = make_client(google)
    await c.day(DAY)  # learns ev3 lives in work@group
    out = await tools.calendar_update(c, {"id": "ev3", "start": "2026-03-10 10:00"}, yes)
    assert out == "Updated [ev3]."
    assert google.bodies[-1] == {
        "start": {"dateTime": "2026-03-10T10:00:00+01:00"},
        "end": {"dateTime": "2026-03-10T10:15:00+01:00"},
    }
    assert await tools.calendar_update(c, {"id": "ev3"}, yes) == "Nothing to change."
    assert await tools.calendar_delete(c, {"id": "ev3"}, yes) == "Deleted [ev3]."
    assert ("DELETE", "/calendars/work@group/events/ev3") in google.calls
    assert (await tools.calendar_delete(c, {"id": "nope"}, yes)).startswith("Error: Google Calendar 404")


async def test_error_text_from_google_is_masked():
    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(403, json={"error": {"message": "No access to calendar me@example.com"}})

    c = GoogleCalendarClient(FakeTokens(), [], TZ, httpx.MockTransport(handler))
    with pytest.raises(CalendarError) as err:
        await c.calendar_list()
    assert str(err.value) == "Google Calendar 403: No access to calendar <email>"


async def test_button_confirm_uses_channel_buttons():
    class Ch:
        async def ask_buttons(self, chat_id, text, options, on_choice, timeout=600):
            self.args = (chat_id, text, options)
            await on_choice("Yes")

    ch = Ch()
    assert await tools.button_confirm(ch, "42")("Delete X") is True
    assert ch.args == ("42", "Calendar: Delete X?", ["Yes", "No"])


def test_server_tool_names(google):
    _, names = tools.create_calendar_server(make_client(google))
    assert names == [
        f"mcp__calendar__calendar_{n}" for n in ("list", "add", "update", "delete", "week", "quick_add")
    ]


async def test_not_authorized_is_an_error_not_a_crash(google):
    out = await tools.calendar_list(make_client(google, ok=False), {"start": "2026-03-10"})
    assert out.startswith("Error: not authorized")


# --- collector, router, dashboard ---------------------------------------------------------------


async def test_collector_briefing_and_evening(tmp_path, google):
    from test_routines import make_ctx

    ctx = make_ctx(tmp_path, calendar=make_client(google))
    facts = await collect("briefing", ctx)
    assert facts["calendar"][0] == "all day Holiday (Work)"
    google.events["me@example.com"].append(
        {
            "id": "ev9",
            "summary": "Gym",
            "start": {"dateTime": "2026-03-11T18:00:00+01:00"},
            "end": {"dateTime": "2026-03-11T19:00:00+01:00"},
        }
    )
    evening = await collect("evening", ctx)
    assert evening["calendar"] == ["tomorrow 18:00–19:00 Gym (Me)"]


async def test_collector_omitted_without_token_or_on_error(tmp_path, google):
    from test_routines import make_ctx

    assert "calendar" not in await collect("briefing", make_ctx(tmp_path))
    no_token = make_ctx(tmp_path, calendar=make_client(google, ok=False))
    assert "calendar" not in await collect("briefing", no_token)
    google.cals = None  # malformed payload
    assert "calendar" not in await collect("briefing", make_ctx(tmp_path, calendar=make_client(google)))


async def test_router_calendar_command(google, monkeypatch):
    from test_core import FakeAgent, FakeChannel, msg

    from personal_claude_assistant.core.router import Router

    c = make_client(google)
    ch = FakeChannel()
    router = Router(FakeAgent(), {"fake": ch}, {"fake": {"1"}}, calendar=c)
    seen = []

    async def fake_events(start, end):
        seen.append((start, end))
        return []

    monkeypatch.setattr(c, "events", fake_events)
    await router.handle(msg("/calendar week"))
    assert ch.sent[-1].text == "No events." and seen[0][1] - seen[0][0] == timedelta(days=7)
    await router.handle(msg("/calendar nope"))
    assert ch.sent[-1].text.startswith("Usage")
    await router.handle(msg("/help"))
    assert "/calendar" in ch.sent[-1].text


async def test_dashboard_panel(google, monkeypatch):
    from personal_claude_assistant.dashboard import panels

    class Ctx:
        calendar = None

    ctx = Ctx()
    assert await panels.calendar(ctx) == {"available": False}
    assert await panels.fingerprint_calendar(ctx) == ""
    ctx.calendar = make_client(google)
    monkeypatch.setattr(ctx.calendar, "today", lambda: DAY)
    d = await panels.calendar(ctx)
    assert d["lines"][0] == "all day Holiday (Work)"
    assert await panels.fingerprint_calendar(ctx) == await panels.fingerprint_calendar(ctx)


# --- auth + config -----------------------------------------------------------------------------


def test_save_token_is_private(tmp_path):
    class Creds:
        def to_json(self):
            return '{"token": "x"}'

    p = tmp_path / "google" / "token.json"
    save_token(p, Creds())
    assert stat.S_IMODE(p.stat().st_mode) == 0o600 and json.loads(p.read_text()) == {"token": "x"}


async def test_token_provider_missing_and_refresh(tmp_path, monkeypatch):
    tp = TokenProvider(tmp_path)
    assert not tp.available()
    with pytest.raises(CalendarAuthError):
        await tp.token()

    class Creds:
        valid = False
        refresh_token = "r"
        token = "old"

    creds = Creds()
    (tmp_path / auth.TOKEN_FILE).write_text("{}")

    def refresh(c):
        c.token, c.valid = "fresh", True

    monkeypatch.setattr(tp, "_load", lambda: creds)
    monkeypatch.setattr(tp, "_refresh", refresh)
    assert await tp.token() == "fresh"


@pytest.mark.parametrize(
    ("error", "expected"), [("TransportError", CalendarError), ("RefreshError", CalendarAuthError)]
)
async def test_token_refresh_offline_is_not_an_auth_error(tmp_path, monkeypatch, error, expected):
    """Offline while the hourly token is due: the calendar is unreachable, the consent is not revoked."""
    from google.auth import exceptions

    class Creds:
        valid = False
        refresh_token = "r"

        def refresh(self, request):
            raise getattr(exceptions, error)("x")

    tp = TokenProvider(tmp_path)
    (tmp_path / auth.TOKEN_FILE).write_text("{}")
    monkeypatch.setattr(tp, "_load", Creds)
    with pytest.raises((CalendarError, CalendarAuthError)) as e:
        await tp.token()
    assert e.type is expected


def test_consent_needs_client_file(tmp_path):
    with pytest.raises(CalendarAuthError, match="client_secret.json"):
        auth.run_consent(tmp_path)


def test_config_resolves_credentials_dir(tmp_path):
    (tmp_path / "config.yaml").write_text("calendar: {enabled: true, calendars: [a@b]}\n")
    s = load_settings(tmp_path / "config.yaml")
    assert s.calendar.enabled and s.calendar.calendars == ["a@b"]
    assert s.calendar.credentials_dir == (tmp_path / "data" / "google").resolve()
