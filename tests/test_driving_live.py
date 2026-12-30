import asyncio
import logging
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from personal_claude_assistant.calendar_g.client import CalendarError, Event
from personal_claude_assistant.config import DrivingConfig
from personal_claude_assistant.core.notice import live_notice
from personal_claude_assistant.driving.client import Route, Spot
from personal_claude_assistant.driving.live import DrivingLive
from personal_claude_assistant.driving.service import DrivingService

BERLIN = ZoneInfo("Europe/Berlin")
START = datetime(2026, 12, 10, 10, 0, tzinfo=BERLIN)
LEAVE = datetime(2026, 12, 10, 9, 20, tzinfo=BERLIN)  # start - 10 min buffer - 30 min drive


class StubClient:
    def __init__(self, live_traffic=True, delay_s=0):
        self.live_traffic, self.delay_s = live_traffic, delay_s

    async def geocode(self, q):
        return Spot("Dest", 52.4, 13.1)

    async def route(self, a, b, arrive=None):
        dep = arrive - timedelta(minutes=30 + self.delay_s // 60) if arrive else None
        return Route(10000, 1800, self.delay_s, dep, arrive, live_traffic=self.live_traffic)


class Cal:
    def __init__(self, events):
        self.list = events

    async def events(self, start, end):
        return self.list


def event(loc="Example Str 5", eid="e1", start=START):
    return Event(eid, "cal", "Cal", "Dentist", start, start + timedelta(hours=1), loc)


def make(client=None, events=None, elsewhere=None):
    sent = []

    async def send(text, live):
        sent.append((text, live))

    svc = DrivingService(
        DrivingConfig(enabled=True),
        client or StubClient(),
        home_pos=lambda: (52.5, 13.4),
        buffer_minutes=10,
        tz=BERLIN,
        now_fn=lambda: datetime(2026, 12, 10, 8, 0, tzinfo=BERLIN),
    )
    cal = Cal(events if events is not None else [event()])
    live = DrivingLive(svc, cal, send, handled_elsewhere=elsewhere)
    return live, sent


def at(h, m):
    return datetime(2026, 12, 10, h, m, tzinfo=BERLIN)


async def test_updates_only_from_lead_and_on_change_with_final_done():
    live, sent = make()
    assert await live.tick(at(8, 0)) == 0  # more than 30 min before leave-by
    assert await live.tick(at(8, 45)) == 0
    assert await live.tick(at(8, 55)) == 1
    assert await live.tick(at(9, 5)) == 0  # nothing changed
    text, data = sent[0]
    assert data["id"] == "leave:car:e1" and data["state"] == "active" and data["mode"] == "car"
    assert data["depart_at"] == LEAVE.isoformat() and data["dest"]["name"] == "Dest"
    assert "09:20" in text
    assert await live.tick(at(9, 21)) == 1
    assert sent[-1][1]["state"] == "done"
    assert await live.tick(at(9, 25)) == 0  # finished: no more updates


async def test_change_in_delay_sends_update():
    client = StubClient(delay_s=0)
    live, sent = make(client)
    await live.tick(at(9, 0))
    client.delay_s = 600
    assert await live.tick(at(9, 3)) == 1
    assert sent[-1][1]["delay_min"] == 10


async def test_keyless_estimate_marked_no_live_traffic():
    live, sent = make(StubClient(live_traffic=False))
    await live.tick(at(9, 0))
    text, data = sent[0]
    assert data["live_traffic"] is False and data["delay_min"] is None
    assert "no live traffic" in text
    n = live_notice(data, text)
    assert n.live is data and n.kind == "time_critical"


async def test_skips_online_unlocated_and_transit_tracked_events():
    live, sent = make(events=[event(""), event("Online"), event(eid="e2")], elsewhere=lambda e: e.id == "e2")
    assert await live.tick(at(9, 0)) == 0 and not sent


async def test_run_logs_calendar_outage_as_warning_and_keeps_going(caplog):
    class Down:
        calls = 0

        async def events(self, start, end):
            Down.calls += 1
            raise CalendarError("Google Calendar unreachable: ConnectTimeout")

    live, _ = make()
    live.calendar, live.interval = Down(), 0.01
    stop = asyncio.Event()
    with caplog.at_level(logging.WARNING):
        task = asyncio.create_task(live.run(stop))
        await asyncio.sleep(0.1)
        stop.set()
        await task
    assert Down.calls >= 2
    assert not [r for r in caplog.records if r.levelno >= logging.ERROR]
    assert any("unreachable" in r.getMessage() for r in caplog.records)


async def test_run_offline_at_token_refresh_logs_no_error(tmp_path, monkeypatch, caplog):
    from google.auth.exceptions import TransportError

    from personal_claude_assistant.calendar_g.auth import TOKEN_FILE, TokenProvider
    from personal_claude_assistant.calendar_g.client import GoogleCalendarClient

    stop = asyncio.Event()

    class Creds:
        valid = False
        refresh_token = "r"

        def refresh(self, request):
            raise TransportError("offline")

    tokens = TokenProvider(tmp_path)
    (tmp_path / TOKEN_FILE).write_text("{}")
    monkeypatch.setattr(tokens, "_load", Creds)
    live, _ = make()
    live.calendar, live.interval = GoogleCalendarClient(tokens), 0.01
    with caplog.at_level(logging.WARNING):
        task = asyncio.create_task(live.run(stop))
        await asyncio.sleep(0.1)
        stop.set()
        await task
    assert not [r for r in caplog.records if r.levelno >= logging.ERROR]
    assert any("unreachable" in r.getMessage() for r in caplog.records)


async def test_bot_down_past_departure_stays_quiet():
    live, sent = make()
    assert await live.tick(at(9, 40)) == 0 and not sent


async def test_run_logs_network_error_as_warning_not_traceback(caplog):
    import asyncio

    import httpx

    live = DrivingLive(None, None, None, interval_seconds=0)  # type: ignore[arg-type]
    stop = asyncio.Event()

    async def boom(now=None):
        stop.set()
        raise httpx.ConnectTimeout("slow")

    live.tick = boom  # type: ignore[method-assign]
    with caplog.at_level("WARNING"):
        await live.run(stop)
    rec = [r for r in caplog.records if "network error" in r.getMessage()]
    assert rec and rec[0].levelname == "WARNING" and rec[0].exc_info is None
