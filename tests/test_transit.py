from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import httpx
import pytest
from fakes import Clock

from personal_claude_assistant.board.store import KvStore
from personal_claude_assistant.calendar_g.client import Event
from personal_claude_assistant.config import TransitConfig
from personal_claude_assistant.transit import plan
from personal_claude_assistant.transit.client import (
    Place,
    RateLimiter,
    TransitClient,
    TransitError,
    parse_journey,
)
from personal_claude_assistant.transit.service import OTHER, TRIPS_KEY, TransitService

BERLIN = ZoneInfo("Europe/Berlin")
DAY = date(2026, 12, 10)


def at(h, m, d=DAY):
    return datetime(d.year, d.month, d.day, h, m, tzinfo=BERLIN)


def iso(h, m):
    return at(h, m).isoformat()


def leg(o, d, dep, arr, line=None, delay=None, walking=False, cancelled=False, planned=None):
    out = {
        "origin": {"name": o},
        "destination": {"name": d},
        "departure": iso(*dep),
        "plannedDeparture": iso(*(planned or dep)),
        "arrival": iso(*arr),
        "plannedArrival": iso(*arr),
        "walking": walking,
        "departureDelay": delay,
    }
    if line:
        out["line"] = {"name": line}
    if cancelled:
        out["cancelled"] = True
    return out


def journey(legs, token=None):
    return {"type": "journey", "legs": legs, "refreshToken": token}


J_BEST = journey(
    [
        leg("Home", "Home Stop", (8, 40), (8, 46), walking=True),
        leg("Home Stop", "Center", (8, 47), (9, 30), "S1", 360, planned=(8, 41)),
    ],
    "tok-best",
)
J_LATE = journey([leg("Home Stop", "Center", (9, 10), (9, 55), "S1", 0)], "tok-late")
J_EARLY = journey([leg("Home Stop", "Center", (8, 10), (9, 0), "RE 5", 0)], "tok-early")


class Api:
    """Fake transport.rest: routes by path, counts requests, refresh answers are swappable."""

    def __init__(self):
        self.calls: list[httpx.Request] = []
        self.journeys = [J_LATE, J_BEST, J_EARLY]
        self.refreshed = {"tok-best": J_BEST}

    def handler(self, req: httpx.Request) -> httpx.Response:
        self.calls.append(req)
        p = req.url.path
        if p == "/locations":
            q = req.url.params["query"]
            if q == "Home Stop":
                return httpx.Response(
                    200,
                    json=[
                        {
                            "type": "stop",
                            "id": "900",
                            "name": "Home Stop",
                            "location": {"latitude": 51.0, "longitude": 6.0},
                        }
                    ],
                )
            if q == "nowhere":
                return httpx.Response(200, json=[])
            return httpx.Response(
                200, json=[{"type": "location", "address": q, "latitude": 51.2, "longitude": 6.8}]
            )
        if p == "/journeys":
            return httpx.Response(200, json={"journeys": self.journeys})
        if p.startswith("/journeys/"):
            tok = p.split("/")[-1]
            return httpx.Response(200, json={"journey": self.refreshed[tok]})
        if p.endswith("/departures"):
            return httpx.Response(
                200,
                json={
                    "departures": [
                        {
                            "when": iso(8, 5),
                            "plannedWhen": iso(8, 3),
                            "delay": 120,
                            "line": {"name": "U79"},
                            "direction": "North",
                            "platform": "2",
                        }
                    ]
                },
            )
        return httpx.Response(404)

    def count(self, prefix):
        return sum(1 for c in self.calls if c.url.path.startswith(prefix))


def ev(title="Dentist", start=None, location="Example Str 5", eid="e1"):
    start = start or at(10, 0)
    end = start + timedelta(hours=1) if isinstance(start, datetime) else start + timedelta(days=1)
    return Event(eid, "cal", "Cal", title, start, end, location)


class FakeCal:
    def __init__(self, events):
        self.list = events

    async def events(self, start, end):
        return [e for e in self.list if not isinstance(e.start, datetime) or start <= e.start < end]


def make(tmp_path, events=None, api=None, sent=None):
    api = api or Api()
    clock = Clock(at(7, 0))

    async def send(text, actions=None):
        sent.append((text, actions))

    client = TransitClient(transport=httpx.MockTransport(api.handler), clock=lambda: 0.0)
    svc = TransitService(
        TransitConfig(enabled=True, home="Home Stop"),
        client,
        KvStore(tmp_path / "s.db"),
        FakeCal(events if events is not None else [ev()]),
        send if sent is not None else None,
        BERLIN,
        clock,
    )
    return svc, api, clock


# --- pure rules ----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "event,reason",
    [
        (ev(location=""), "no location"),
        (ev(location="Microsoft Teams Meeting"), "online"),
        (ev(location="https://zoom.us/j/123"), "online"),
        (ev(location="Online"), "online"),
        (ev(start=DAY), "all-day"),
        (ev(location="home stop"), "at home"),
        (ev(), None),
    ],
)
def test_skip_rules(event, reason):
    assert plan.skip_reason(event, "Home Stop") == reason


def test_choose_latest_fitting_journey():
    js = [parse_journey(j) for j in (J_LATE, J_BEST, J_EARLY)]
    assert plan.choose(js, at(9, 50)).refresh_token == "tok-best"
    # nothing arrives in time: earliest arrival
    assert plan.choose(js, at(8, 30)).refresh_token == "tok-early"
    cancelled = journey([leg("A", "B", (8, 50), (9, 20), "S1", 0, cancelled=True)])
    assert plan.choose([parse_journey(cancelled), js[2]], at(9, 50)).refresh_token == "tok-early"


def test_same_place_by_distance():
    a = Place("x", lat=51.0, lon=6.0, kind="location")
    assert plan.same_place(a, Place("y", lat=51.001, lon=6.001, kind="location"))
    assert not plan.same_place(a, Place("z", lat=51.2, lon=6.8, kind="location"))


# --- service -------------------------------------------------------------------------------------


async def test_plan_reminder_button_and_no_duplicates(tmp_path):
    sent: list = []
    svc, api, clock = make(tmp_path, sent=sent)
    assert await svc.tick() == []  # planned, nothing due yet
    assert api.count("/journeys") == 1
    trip = next(iter(svc._trips().values()))
    assert trip["leave_by"] == iso(8, 40) and trip["target"] == iso(9, 50)

    await svc.tick()  # stored: no replanning
    assert api.count("/journeys") == 1

    clock.t = at(8, 25)  # leave-by − 15 min (and past the 30-min check)
    texts = await svc.tick()
    assert texts[-1] == "🚆 Leave by 08:40 for Dentist — S1 08:47 from Home Stop, +6 min delay"
    text, actions = sent[-1]
    assert list(actions) == [OTHER]
    await svc.tick()  # reminded once only
    assert sum("Leave by" in t for t, _ in sent) == 1

    await actions[OTHER]()
    assert sent[-1][0].startswith("Other connections for Dentist:")
    assert "RE 5" in sent[-1][0]


async def test_delay_shift_threshold_and_cancellation(tmp_path):
    sent: list = []
    svc, api, clock = make(tmp_path, sent=sent)
    await svc.tick()
    clock.t = at(8, 25)
    await svc.tick()  # reminder (also covers the 30-min check)
    n = len(sent)

    # +3 min is below the 5-min threshold
    api.refreshed["tok-best"] = journey(
        [
            leg("Home", "Home Stop", (8, 43), (8, 49), walking=True),
            leg("Home Stop", "Center", (8, 50), (9, 33), "S1", 540, planned=(8, 41)),
        ],
        "tok-best",
    )
    api.calls.clear()
    svc.client._cache.clear()
    clock.t = at(8, 31)  # 10-min check
    assert await svc.tick() == []
    assert len(sent) == n and api.count("/journeys/") == 1

    # a later shift of 7 min (vs the 08:40 that was announced) notifies
    trips = svc._trips()
    k = next(iter(trips))
    trips[k]["checks"] = [30]
    svc._save(trips)
    api.refreshed["tok-best"] = journey(
        [
            leg("Home", "Home Stop", (8, 47), (8, 53), walking=True),
            leg("Home Stop", "Center", (8, 54), (9, 37), "S1", 780, planned=(8, 41)),
        ],
        "tok-best",
    )
    svc.client._cache.clear()
    clock.t = at(8, 34)  # 10-min check of the (now 08:43) leave-by
    texts = await svc.tick()
    assert texts == [
        "⏱ Leave-by moved for Dentist: now 08:47 (was 08:40) — S1 08:54 from Home Stop, +13 min delay"
    ]

    # cancellation: replanned to another connection
    trips = svc._trips()
    trips[k]["checks"] = []
    svc._save(trips)
    api.refreshed["tok-best"] = journey(
        [leg("Home Stop", "Center", (8, 47), (9, 30), "S1", 0, cancelled=True)], "tok-best"
    )
    api.journeys = [J_EARLY, journey([leg("Home Stop", "Center", (8, 50), (9, 40), "RB 2", 0)], "tok-rb")]
    svc.client._cache.clear()
    clock.t = at(8, 38)
    texts = await svc.tick()
    assert texts[0].startswith("❌ S1 08:54 for Dentist was cancelled — new: leave by 08:50, RB 2")


async def test_skips_online_allday_and_home(tmp_path):
    events = [
        ev("Standup", location="Teams", eid="a"),
        ev("Holiday", start=DAY, eid="b"),
        ev("At home", location="Example Home Address", eid="c"),
    ]
    svc, api, _ = make(tmp_path, events=events, sent=[])
    svc.cfg = svc.cfg.model_copy(update={"home": "Example Home Address"})
    assert await svc.tick() == []
    assert api.count("/journeys") == 0


async def test_briefing_line_and_tools(tmp_path):
    svc, api, _ = make(tmp_path)
    line = await svc.briefing()
    assert line == "🚆 Dentist 10:00: leave by 08:40 — S1 08:47 from Home Stop, +6 min delay"
    assert "leave by 08:40" in await svc.leave_by("dent")
    deps = await svc.departures_text()
    assert "U79 → North [2] (+2 min delay)" in deps
    j = await svc.journey_text("Example Str 5", arrive_by="09:50")
    assert "arrive by 09:50" in j and "08:40–09:30 · S1" in j
    assert "Could not find" in await svc.journey_text("nowhere")


async def test_degrades_on_timeout(tmp_path):
    def boom(req):
        raise httpx.ReadTimeout("slow")

    svc, _, _ = make(tmp_path, sent=[])
    svc.client.transport = httpx.MockTransport(boom)
    assert await svc.briefing() is None
    assert await svc.tick() == []
    assert "unavailable" in await svc.departures_text("Somewhere")


# --- client: cache + rate limit ------------------------------------------------------------------


async def test_client_caches():
    api = Api()
    t = {"now": 0.0}
    c = TransitClient(transport=httpx.MockTransport(api.handler), clock=lambda: t["now"])
    await c.locations("Home Stop")
    await c.locations("Home Stop")
    assert api.count("/locations") == 1
    await c.departures("900")
    t["now"] = 31
    await c.departures("900")  # departures expire after 30 s
    assert api.count("/stops") == 2
    await c.locations("Home Stop")
    assert api.count("/locations") == 1


async def test_coordinates_are_sent_with_five_decimals():
    seen: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(req)
        return httpx.Response(200, json=[])

    c = TransitClient(transport=httpx.MockTransport(handler))
    await c.nearby(51.123456789012, 6.987654321098)
    assert dict(seen[0].url.params) == {"latitude": "51.12346", "longitude": "6.98765", "results": "1"}
    await c.nearby(51.123459, 6.987651)  # the same spot after rounding: answered from the cache
    assert len(seen) == 1
    assert Place("Somewhere 1", None, 51.123456789012, 6.987654321098, "location").as_param("from") == {
        "from.address": "Somewhere 1",
        "from.latitude": "51.12346",
        "from.longitude": "6.98765",
    }


async def test_rate_limiter_waits_then_refuses():
    t = {"now": 0.0}
    slept: list[float] = []

    async def sleep(s):
        slept.append(s)
        t["now"] += s

    rl = RateLimiter(2, clock=lambda: t["now"], sleep=sleep, max_wait=70)
    for _ in range(3):
        await rl.acquire()
    assert slept == [60]

    strict = RateLimiter(1, clock=lambda: t["now"], sleep=sleep, max_wait=5)
    await strict.acquire()
    with pytest.raises(TransitError):
        await strict.acquire()


async def test_products_filter_param():
    api = Api()
    c = TransitClient(products=["suburban", "bus"], transport=httpx.MockTransport(api.handler))
    await c.departures("900")
    params = api.calls[0].url.params
    assert params["suburban"] == "true" and params["national"] == "false"


async def test_trip_for_event_for_widgets(tmp_path):
    svc, _, clock = make(tmp_path)
    t = await svc.trip_for_event(ev())
    assert t is not None and t.line == "S1" and t.delay_min == 6
    assert await svc.trip_for_event(ev(location="")) is None  # skipped: no location
    assert await svc.trip_for_event(ev(start=DAY)) is None  # all-day
    clock.t = at(11, 0)
    assert await svc.trip_for_event(ev()) is None  # already started


async def test_widget_lookup_keeps_what_the_tick_saved_meanwhile(tmp_path):
    """The lookup waits for the network; the background tick may save in that time (reminder sent,
    another event planned). The lookup must write on top of that, not its copy from before the wait."""
    svc, _, _ = make(tmp_path)
    first = await svc.trip_for_event(ev())
    k = svc.key(ev())
    other = svc.key(ev(eid="e2"))
    real_fresh, real_plan = svc._fresh, svc.plan_event

    def tick_saves(**flags):
        trips = svc._trips()
        trips[k] = {**trips.get(k, first.to_json()), **flags}
        trips[other] = first.to_json()
        svc._save(trips)

    async def fresh(t):
        out = await real_fresh(t)
        tick_saves(reminded=True)
        return out

    svc._fresh = fresh
    t = await svc.trip_for_event(ev())
    stored = svc._trips()
    assert t.reminded and stored[k]["reminded"] is True and other in stored
    assert stored[k]["line"] == "S1"  # the refreshed journey is still applied

    svc.kv.delete(TRIPS_KEY)  # not planned yet: the tick plans it while the lookup is planning too

    async def plan_event(e):
        out = await real_plan(e)
        tick_saves(reminded=True)
        return out

    svc._fresh, svc.plan_event = real_fresh, plan_event
    t = await svc.trip_for_event(ev())
    assert t.reminded and svc._trips()[k]["reminded"] is True and other in svc._trips()


class FakeDriving:
    def __init__(self, line="🚗 Car: leave by 09:05 — 25 min (+4 min traffic), 18.2 km", boom=False):
        self.line, self.boom, self.events = line, boom, []

    async def event_line(self, event):
        self.events.append(event)
        if self.boom:
            raise RuntimeError("down")
        return self.line


async def test_car_line_in_briefing_and_reminder(tmp_path):
    sent: list = []
    svc, _, clock = make(tmp_path, sent=sent)
    svc.driving = FakeDriving()
    line = await svc.briefing()
    assert line.splitlines()[1] == "🚗 Car: leave by 09:05 — 25 min (+4 min traffic), 18.2 km"
    clock.t = at(8, 25)
    texts = await svc.tick()
    assert texts[-1].endswith("\n🚗 Car: leave by 09:05 — 25 min (+4 min traffic), 18.2 km")
    svc.driving = FakeDriving(boom=True)  # car errors never break the transit line
    assert "\n" not in await svc.briefing()
    svc.driving = FakeDriving(line=None)
    assert "\n" not in await svc.briefing()


async def test_leave_by_reminder_goes_out_from_the_stored_plan_when_the_service_is_down(tmp_path):
    sent: list = []
    svc, _api, clock = make(tmp_path, sent=sent)
    await svc.tick()  # planned: leave by 08:40

    def boom(req):
        raise httpx.ReadTimeout("slow")

    svc.client.transport = httpx.MockTransport(boom)
    svc.client.clock = lambda: 3600.0  # the answers cached while planning are long out of date
    clock.t = at(8, 25)
    await svc.tick()
    await svc.tick()
    assert [t.split(" for ")[0] for t, _ in sent] == ["🚆 Leave by 08:40"]
