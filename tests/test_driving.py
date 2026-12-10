from datetime import date, datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import httpx

from personal_claude_assistant.calendar_g.client import Event
from personal_claude_assistant.channels.app_ch import card_json
from personal_claude_assistant.channels.discord_ch import DiscordChannel
from personal_claude_assistant.config import DiscordConfig, DrivingConfig
from personal_claude_assistant.core.interfaces import OutgoingMessage
from personal_claude_assistant.driving.card import maps_url, route_card
from personal_claude_assistant.driving.client import DrivingClient, DrivingError, route_points, simplify
from personal_claude_assistant.driving.service import DrivingService
from personal_claude_assistant.driving.tools import NAMES, RouteCards, create_driving_server

BERLIN = ZoneInfo("Europe/Berlin")
KEY = "test-secret-key"
DEST = "Dest 1"
CAR = "🚗 Car: leave by 09:05 — 25 min (+4 min traffic), 18.2 km"
NOW = datetime(2026, 12, 10, 7, 0, tzinfo=BERLIN)


class Api:
    def __init__(self, status=200):
        self.calls: list[httpx.Request] = []
        self.status = status
        self.n_points = 1200

    def handler(self, req: httpx.Request) -> httpx.Response:
        self.calls.append(req)
        if self.status != 200:
            return httpx.Response(self.status, text=f"bad key {req.url.params.get('key')}")
        p = req.url.path
        if p.startswith("/search/2/search/"):
            if "nowhere" in p:
                return httpx.Response(200, json={"results": []})
            hit = {"position": {"lat": 52.4, "lon": 13.1}, "address": {"freeformAddress": DEST}}
            return httpx.Response(200, json={"results": [hit]})
        if p.startswith("/routing/1/calculateRoute/"):
            arrive = req.url.params.get("arriveAt")
            dep = "2026-12-10T09:05:00+01:00" if arrive else "2026-12-10T07:00:00+01:00"
            summary = {
                "lengthInMeters": 18234,
                "travelTimeInSeconds": 1500,
                "trafficDelayInSeconds": 240,
                "departureTime": dep,
                "arrivalTime": arrive or "2026-12-10T07:25:00+01:00",
            }
            legs = [
                {
                    "points": [
                        {"latitude": 52.52 - i * 0.0001, "longitude": 13.40 - i * 0.00005 * (i % 7)}
                        for i in range(self.n_points)
                    ]
                }
            ]
            return httpx.Response(200, json={"routes": [{"summary": summary, "legs": legs}]})
        return httpx.Response(404)

    def count(self, prefix):
        return sum(c.url.path.startswith(prefix) for c in self.calls)


def make(api=None, cap=500, here=None, home=(52.52, 13.40), clock=lambda: 0.0, today=lambda: NOW.date()):
    api = api or Api()
    client = DrivingClient(
        KEY, daily_cap=cap, transport=httpx.MockTransport(api.handler), clock=clock, today=today
    )
    svc = DrivingService(
        DrivingConfig(enabled=True),
        client,
        here=lambda: here,
        home_pos=lambda: home,
        buffer_minutes=10,
        tz=BERLIN,
        now_fn=lambda: NOW,
    )
    return svc, api


async def test_drive_time_now_and_arrive_by():
    svc, api = make()
    text = await svc.drive_time_text("Example Str 5")
    assert text == "🚗 home → Dest 1: 25 min (+4 min traffic), 18.2 km"
    assert api.calls[-1].url.params["departAt"] == "now"
    assert api.calls[-1].url.params["traffic"] == "true"
    text = await svc.drive_time_text("Example Str 5", arrive_by="09:30")
    assert text.endswith("leave by 09:05 to arrive by 09:30")
    assert api.calls[-1].url.params["arriveAt"] == "2026-12-10T09:30:00+01:00"
    assert "Could not find" in await svc.drive_time_text("nowhere")
    assert "HH:MM" in await svc.drive_time_text("x", arrive_by="soon")


async def test_origin_current_position_and_explicit():
    svc, api = make(here=(48.1, 11.5))
    assert (await svc.drive_time_text("Dest")).startswith("🚗 current location → Dest 1")
    assert "/48.10000,11.50000:" in api.calls[-1].url.path
    assert (await svc.drive_time_text("Dest", origin="Somewhere")).startswith("🚗 Dest 1 → Dest 1")
    svc, _ = make(home=None)
    assert "Origin unknown" in await svc.drive_time_text("Dest")


async def test_caches_route_and_geocode():
    t = {"now": 0.0}
    svc, api = make(clock=lambda: t["now"])
    await svc.drive_time_text("Example Str 5")
    await svc.drive_time_text("Example Str 5")
    assert api.count("/routing") == 1 and api.count("/search") == 1
    t["now"] = 301  # route expired, geocode still cached
    await svc.drive_time_text("Example Str 5")
    assert api.count("/routing") == 2 and api.count("/search") == 1


async def test_daily_cap_and_reset():
    day = {"d": date(2026, 12, 10)}
    svc, api = make(cap=2, today=lambda: day["d"])
    assert "25 min" in await svc.drive_time_text("A")  # geocode + route = 2
    assert "cap reached" in await svc.drive_time_text("B")
    day["d"] = date(2026, 12, 11)
    assert "25 min" in await svc.drive_time_text("B")


async def test_errors_never_leak_key():
    def unreachable(req):
        raise httpx.ConnectError(str(req.url))  # httpx errors carry the URL (with the key)

    for transport in (Api(status=403).handler, unreachable):
        client = DrivingClient(KEY, transport=httpx.MockTransport(transport))
        try:
            await client.route((1, 2), (3, 4))
        except DrivingError as e:
            assert KEY not in str(e) and e.__cause__ is None
        else:
            raise AssertionError("expected DrivingError")
    svc, _ = make(api=Api(status=403))
    text = await svc.drive_time_text("Dest")
    assert "TomTom API 403" in text and KEY not in text


async def test_event_line():
    svc, api = make()
    start = datetime(2026, 12, 10, 10, 0, tzinfo=BERLIN)

    def ev(loc):
        return Event("e1", "cal", "Cal", "Dentist", start, start + timedelta(hours=1), loc)

    assert await svc.event_line(ev("Example Str 5")) == CAR
    assert api.calls[-1].url.params["arriveAt"] == "2026-12-10T09:50:00+01:00"  # start − buffer
    assert await svc.event_line(ev("")) is None
    svc, _ = make(api=Api(status=500))
    assert await svc.event_line(ev("Example Str 5")) is None


async def test_tool_server():
    svc, _ = make()
    server, names = create_driving_server(svc)
    assert names == NAMES == ["mcp__driving__drive_time"]
    assert server["name"] == "driving"


def test_simplify_keeps_ends_and_limits_points():
    line = [(50 + i * 0.001, 7.0) for i in range(1000)]  # straight: only the ends matter
    assert simplify(line) == [line[0], line[-1]]
    zig = [(50 + i * 0.001, 7.0 + (0.01 if i % 2 else 0)) for i in range(2000)]  # nothing to drop
    out = simplify(zig)
    assert 2 <= len(out) <= 300 and out[0] == zig[0] and out[-1] == zig[-1]
    short = [(1.0, 2.0), (1.5, 2.5)]
    assert simplify(short) == short


def test_route_points_from_legs():
    r = {
        "legs": [
            {"points": [{"latitude": 1, "longitude": 2}, {"latitude": 1, "longitude": 2}]},
            {"points": [{"latitude": 3, "longitude": 4}, {"bad": 1}]},
        ]
    }
    assert route_points(r) == [(1.0, 2.0), (3.0, 4.0)]
    assert route_points({}) == []


async def test_route_geometry_in_same_call_and_cached():
    svc, api = make()
    text, res = await svc.drive_time("Example Str 5", arrive_by="09:30")
    assert res is not None and text.startswith("🚗 home → Dest 1")
    assert api.count("/routing") == 1
    assert api.calls[-1].url.params["routeRepresentation"] == "polyline"
    pts = res.route.points
    assert 2 <= len(pts) <= 300 and pts[0] == (52.52, 13.4)
    _, again = await svc.drive_time("Example Str 5", arrive_by="09:30")
    assert api.count("/routing") == 1 and again.route is res.route  # simplified route cached
    _, card = route_card(res)
    d = card_json(card)
    assert d["kind"] == "route" and d["data"]["minutes"] == 25 and d["data"]["delay_min"] == 4
    assert d["data"]["km"] == 18.2 and d["data"]["leave_by"] == "09:05"
    assert d["data"]["points"][0] == [52.52, 13.4]
    assert d["data"]["maps_url"] == (
        "https://www.google.com/maps/dir/?api=1&origin=52.52000,13.40000&destination=52.40000,13.10000"
        "&travelmode=driving"
    )
    assert await svc.drive_time("nowhere") == ("Could not find 'nowhere'.", None)


class Sink:
    def __init__(self):
        self.sent: list[OutgoingMessage] = []

    async def send(self, msg):
        self.sent.append(msg)
        return [str(len(self.sent))]


async def test_tool_posts_one_card_per_distinct_route():
    svc, _ = make()
    sink = Sink()
    assert create_driving_server(svc, sink, "c1")[1] == NAMES
    cards = RouteCards(sink, "c1")
    _, res = await svc.drive_time("A")
    assert await cards.post(res) is True
    assert await cards.post(res) is False  # same route again in this turn
    _, other = await svc.drive_time("B", origin="Somewhere")
    other.start = (48.0, 11.0)
    assert await cards.post(other) is True
    third = SimpleNamespace(**{**other.__dict__, "start": (47.0, 10.0)})
    assert await cards.post(third) is False  # max 2 per turn
    assert len(sink.sent) == 2
    msg = sink.sent[0]
    assert msg.chat_id == "c1" and msg.card.kind == "route" and msg.importance == "low"
    assert "Open in Google Maps" in msg.text and maps_url(res.start, res.end) in msg.text
    assert await RouteCards(None, "c1").post(res) is False  # no channel: no card


async def test_discord_route_card_is_text_with_link():
    svc, _ = make()
    _, res = await svc.drive_time("A")
    text, card = route_card(res)
    ch = DiscordChannel("token", DiscordConfig(allowed_users=[1]))
    sent = []

    async def no_card(*a, **k):
        raise AssertionError("route cards are not rendered on Discord")

    class Target:
        id = 5

        async def send(self, content, reference=None):
            sent.append(content)
            return SimpleNamespace(id=9)

    async def get_channel(chat_id):
        return Target()

    ch._send_card = no_card
    ch._get_channel = get_channel
    await ch._send(OutgoingMessage("5", text, card=card))
    assert len(sent) == 1 and "[Open in Google Maps](<https://www.google.com/maps/dir/" in sent[0]
