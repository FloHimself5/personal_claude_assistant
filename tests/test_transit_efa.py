"""EFA (VRR) backend: fixtures mirror the recorded rapidJSON shapes (trimmed); no network."""

from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import httpx

from personal_claude_assistant.board.store import KvStore
from personal_claude_assistant.calendar_g.client import Event
from personal_claude_assistant.config import TransitConfig
from personal_claude_assistant.transit.efa import EfaClient, parse_efa_journey
from personal_claude_assistant.transit.service import TransitService

BERLIN = ZoneInfo("Europe/Berlin")
DAY = date(2026, 12, 10)


def z(h, m):
    """UTC ISO string as EFA sends it (Berlin = UTC+1 in December)."""
    return f"2026-12-10T{h:02d}:{m:02d}:00Z"


def stop(sid, name, short, lat, lon, quality=1000):
    return {
        "id": sid,
        "name": name,
        "disassembledName": short,
        "coord": [lat, lon],
        "type": "stop",
        "matchQuality": quality,
        "parent": {"id": "placeID:1", "name": name.split(",")[0], "type": "locality"},
    }


HOME = stop("de:99999:18235", "Beispielstadt, Beispielstadt Hbf", "Beispielstadt Hbf", 12.3203, 3.4930)
ADDRESS = {
    "id": "streetID:1",
    "name": "Köln, Example Str 5",
    "coord": [12.3260, 3.4784],
    "type": "singlehouse",
    "matchQuality": 250,
}
NEAR_STOP = stop("de:99999:18234", "Beispielstadt, Neumarkt", "Neumarkt", 12.32, 3.48, 873)


def walk(o, d, dep, arr):
    return {
        "origin": {"name": o, "departureTimePlanned": z(*dep), "departureTimeEstimated": z(*dep)},
        "destination": {"name": d, "arrivalTimePlanned": z(*arr), "arrivalTimeEstimated": z(*arr)},
        "transportation": {"product": {"class": 100, "name": "footpath"}},
    }


def ride(o, d, dep, arr, transport, status=("MONITORED",), est_dep=None, est_arr=None):
    leg = {
        "origin": {"name": o, "departureTimePlanned": z(*dep)},
        "destination": {"name": d, "arrivalTimePlanned": z(*arr)},
        "transportation": transport,
        "realtimeStatus": list(status),
        "isRealtimeControlled": bool(status),
    }
    if est_dep:
        leg["origin"]["departureTimeEstimated"] = z(*est_dep)
    if est_arr:
        leg["destination"]["arrivalTimeEstimated"] = z(*est_arr)
    return leg


RE1 = {
    "name": "Regionalzug RE 1 (RRX)",
    "disassembledName": "RE1",
    "number": "RE 1 (RRX)",
    "product": {"class": 13, "name": "Regionalzug"},
    "destination": {"name": "Aachen Hbf"},
    "properties": {"trainType": "RE"},
}
ICE = {
    "name": "ICE 1021 InterCityExpress",
    "number": "1021",
    "product": {"id": 0, "class": 16, "name": "Zug"},
    "destination": {"name": "Beispielstadt Hbf"},
    "properties": {"trainType": "ICE"},
}
J_BEST = {
    "legs": [
        walk("Köln, Example Str 5", "Beispielstadt Hbf", (7, 40), (7, 46)),
        ride(
            "Beispielstadt Hbf", "Beispielstadt Hbf", (7, 47), (8, 20), RE1, est_dep=(7, 53), est_arr=(8, 26)
        ),
    ]
}
J_EARLY = {"legs": [ride("Beispielstadt Hbf", "Beispielstadt Hbf", (7, 10), (7, 34), ICE, status=())]}
J_CANCELLED = {
    "legs": [
        ride("Beispielstadt Hbf", "Beispielstadt Hbf", (7, 50), (8, 15), ICE, ("MONITORED", "TRIP_CANCELLED"))
    ]
}
DM = {
    "stopEvents": [
        {
            "isRealtimeControlled": True,
            "realtimeStatus": ["MONITORED"],
            "location": {"name": "Beispielstadt Hbf", "properties": {"platform": "17", "platformName": "17"}},
            "departureTimePlanned": z(7, 3),
            "departureTimeEstimated": z(7, 8),
            "transportation": RE1,
        },
        {
            "location": {"name": "Beispielstadt Hbf", "properties": {"platformName": "18"}},
            "departureTimePlanned": z(7, 1),
            "transportation": ICE,
        },
    ]
}


class Efa:
    """Fake efa.vrr.de: routes by endpoint, records requests."""

    def __init__(self):
        self.calls: list[httpx.Request] = []
        self.journeys = [J_EARLY, J_BEST]

    def handler(self, req: httpx.Request) -> httpx.Response:
        self.calls.append(req)
        p, q = req.url.path, req.url.params
        assert q["outputFormat"] == "rapidJSON"
        if p.endswith("/XML_STOPFINDER_REQUEST"):
            if q["type_sf"] == "coord":
                assigned = [{**NEAR_STOP, "distance": 400}, {**HOME, "distance": 150}]
                loc = {"type": "address", "assignedStops": assigned}
                return httpx.Response(200, json={"locations": [loc]})
            name = q["name_sf"]
            if name == "nowhere":
                return httpx.Response(200, json={"systemMessages": []})
            if name == "Home Stop":
                return httpx.Response(200, json={"locations": [HOME]})
            return httpx.Response(200, json={"locations": [NEAR_STOP, ADDRESS]})
        if p.endswith("/XML_TRIP_REQUEST2"):
            return httpx.Response(200, json={"journeys": self.journeys})
        if p.endswith("/XML_DM_REQUEST"):
            return httpx.Response(200, json=DM)
        return httpx.Response(404)

    def last(self, endpoint):
        return next(c for c in reversed(self.calls) if c.url.path.endswith(endpoint)).url.params


def client(api, **kw):
    return EfaClient(transport=httpx.MockTransport(api.handler), clock=lambda: 0.0, **kw)


def test_parse_journey_realtime_walk_and_lines():
    j = parse_efa_journey(J_BEST)
    walk_leg, re1 = j.legs
    assert walk_leg.walking and walk_leg.line == "" and walk_leg.delay_min is None
    assert re1.line == "RE1" and re1.delay_min == 6 and not re1.cancelled
    assert re1.departure == datetime(2026, 12, 10, 7, 53, tzinfo=UTC)
    assert re1.planned_departure == datetime(2026, 12, 10, 7, 47, tzinfo=UTC)
    assert j.refresh_token is None and j.first_ride is re1
    early = parse_efa_journey(J_EARLY).legs[0]
    assert early.line == "ICE 1021" and early.delay_min is None  # no realtime -> unknown, planned time
    assert parse_efa_journey(J_CANCELLED).cancelled


async def test_locations_prefers_address_and_shortens_stop_names():
    api = Efa()
    c = client(api)
    [home] = await c.locations("Home Stop")
    assert (home.name, home.id, home.kind, home.lat) == (
        "Beispielstadt Hbf",
        "de:99999:18235",
        "stop",
        12.3203,
    )
    [addr] = await c.locations("Example Str 5, Köln")  # house number -> address beats stop
    assert addr.kind == "location" and addr.id is None and (addr.lat, addr.lon) == (12.3260, 3.4784)
    [st] = await c.locations("Hohe Str")
    assert st.id == "de:99999:18234" and st.name == "Beispielstadt, Neumarkt"
    assert await c.locations("nowhere") == []
    assert api.calls[0].url.params["coordOutputFormat"] == "WGS84[DD.ddddd]"


async def test_nearby_uses_assigned_stops_by_distance():
    api = Efa()
    near = await client(api).nearby(12.32, 3.49, 2)
    assert [p.id for p in near] == ["de:99999:18235", "de:99999:18234"]
    assert api.last("XML_STOPFINDER_REQUEST")["name_sf"] == "3.49000:12.32000:WGS84[DD.ddddd]"


async def test_journeys_arrive_by_and_depart_at_params():
    api = Efa()
    c = client(api)
    home = (await c.locations("Home Stop"))[0]
    dest = (await c.locations("Example Str 5"))[0]
    js = await c.journeys(home, dest, arrival=datetime(2026, 12, 10, 9, 50, tzinfo=BERLIN), results=3)
    assert len(js) == 2
    q = api.last("XML_TRIP_REQUEST2")
    assert (q["type_origin"], q["name_origin"]) == ("any", "de:99999:18235")
    assert (q["type_destination"], q["name_destination"]) == ("coord", "3.47840:12.32600:WGS84[DD.ddddd]")
    assert (q["itdDate"], q["itdTime"], q["itdTripDateTimeDepArr"]) == ("20261210", "0950", "arr")
    assert q["calcNumberOfTrips"] == "3" and q["useRealtime"] == "1"
    await c.journeys(home, dest, departure=datetime(2026, 12, 10, 7, 5, tzinfo=UTC))
    q = api.last("XML_TRIP_REQUEST2")
    assert (q["itdTime"], q["itdTripDateTimeDepArr"]) == ("0805", "dep")  # converted to Berlin time


async def test_departures_sorted_with_delay_and_platform():
    api = Efa()
    deps = await client(api).departures("de:99999:18235", 5)
    assert [(d.line, d.platform, d.delay_min) for d in deps] == [("ICE 1021", "18", None), ("RE1", "17", 5)]
    assert deps[1].direction == "Aachen Hbf"
    assert api.last("XML_DM_REQUEST")["name_dm"] == "de:99999:18235"


async def test_products_filter_and_cache():
    api = Efa()
    c = client(api, products=["suburban", "regional"])
    await c.departures("x")
    await c.departures("x")
    assert len(api.calls) == 1  # cached
    q = api.calls[0].url.params
    assert q["excludedMeans"] == "checkbox" and q["exclMOT_5"] == "1" and q["exclMOT_16"] == "1"
    assert "exclMOT_1" not in q and "exclMOT_13" not in q
    await client(api).departures("y")
    assert "excludedMeans" not in api.last("XML_DM_REQUEST")


async def test_service_works_on_efa(tmp_path):
    api = Efa()
    now = datetime(2026, 12, 10, 7, 0, tzinfo=BERLIN)
    start = now + timedelta(hours=3)
    event = Event("e1", "cal", "Cal", "Dentist", start, start + timedelta(hours=1), "Example Str 5")

    class Cal:
        async def events(self, start, end):
            return [event]

    cfg = TransitConfig(enabled=True, home="Home Stop")
    svc = TransitService(cfg, client(api), KvStore(tmp_path / "s.db"), Cal(), None, BERLIN, lambda: now)
    line = await svc.briefing()
    assert line is not None and "RE1" in line and "+6 min" in line
    t = await svc.trip_for_event(event)
    assert t is not None and t.line == "RE1" and t.refresh is None
    assert "RE1" in await svc.departures_text("Home Stop")
    assert "Could not find" in await svc.journey_text("nowhere")
