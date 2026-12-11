"""Saved places (zones) as destinations: resolver, driving and transit use them before geocoding."""

import pytest

from personal_claude_assistant.config import DrivingConfig, TransitConfig
from personal_claude_assistant.driving.client import Route
from personal_claude_assistant.driving.service import DrivingService
from personal_claude_assistant.location.zones import Zone, match_zone
from personal_claude_assistant.transit.client import Place
from personal_claude_assistant.transit.service import TransitService

GYM = Zone("Gym", 52.0, 13.0, 150, "user")
ZONES = [GYM, Zone("Fitnessstudio Süd", 51.0, 12.0, 150, "user"), Zone("home", 50.0, 10.0, 150, "config")]


@pytest.mark.parametrize(
    "q", ["gym", "Gym", "the gym", "my gym", "zum Gym", "ins gym", "the gyms", "  GYM  "]
)
def test_match(q):
    assert match_zone(ZONES, q) is GYM


def test_umlaut_and_home():
    assert match_zone(ZONES, "zum fitnessstudio sued").name == "Fitnessstudio Süd"
    assert match_zone(ZONES, "my home").name == "home"


@pytest.mark.parametrize("q", ["gymnasium", "gym street 5", "fitness", "gy", "", "the", "Main St 1"])
def test_no_false_match(q):
    assert match_zone(ZONES, q) is None


class Geo:
    name, lat, lon = "Geocoded", 1.0, 2.0


class FakeDriveClient:
    def __init__(self):
        self.geocoded: list[str] = []
        self.routes: list[tuple] = []

    async def geocode(self, q):
        self.geocoded.append(q)
        return Geo()

    async def route(self, a, b, arrive=None):
        self.routes.append((a, b))
        return Route(10_000, 600, 0, None, None)


def drive_svc(client, place_for=None):
    return DrivingService(
        DrivingConfig(enabled=True), client, home_pos=lambda: (50.0, 10.0), place_for=place_for
    )


async def test_driving_uses_zone_without_geocoding():
    c = FakeDriveClient()
    text, res = await drive_svc(c, lambda q: match_zone(ZONES, q)).drive_time("the gym")
    assert c.geocoded == [] and c.routes == [((50.0, 10.0), (52.0, 13.0))]
    assert "(saved place: Gym)" in text and res.destination == "Gym"
    # origin too
    c2 = FakeDriveClient()
    await drive_svc(c2, lambda q: match_zone(ZONES, q)).drive_time("Elsewhere 5", origin="my gym")
    assert c2.routes[0][0] == (52.0, 13.0) and c2.geocoded == ["Elsewhere 5"]


async def test_driving_fallback_unchanged():
    c = FakeDriveClient()
    text, _ = await drive_svc(c, lambda q: match_zone(ZONES, q)).drive_time("Main St 1")
    assert c.geocoded == ["Main St 1"] and "saved place" not in text
    c2 = FakeDriveClient()
    await drive_svc(c2).drive_time("gym")
    assert c2.geocoded == ["gym"]


class FakeTransitClient:
    def __init__(self, near=True):
        self.near, self.searched, self.nearby_calls = near, [], []

    async def nearby(self, lat, lon, results=1):
        self.nearby_calls.append((lat, lon))
        return [Place("Gym Stop", "stop1", lat, lon, "stop")] if self.near else []

    async def locations(self, q, results=1):
        self.searched.append(q)
        return [Place("Found", "x", 0.0, 0.0, "stop")]


class Kv:
    def __init__(self):
        self.d = {}

    def get(self, k):
        return self.d.get(k)

    def set(self, k, v):
        self.d[k] = v


def transit_svc(client, with_places=True):
    return TransitService(
        TransitConfig(enabled=True),
        client,
        Kv(),
        place_for=(lambda q: match_zone(ZONES, q)) if with_places else None,
    )


async def test_transit_resolves_zone_to_nearest_stop():
    c = FakeTransitClient()
    p = await transit_svc(c).resolve("zum Gym")
    assert p.name == "Gym Stop" and c.nearby_calls == [(52.0, 13.0)] and c.searched == []


async def test_transit_zone_without_stop_is_coordinates():
    p = await transit_svc(FakeTransitClient(near=False)).resolve("gym")
    assert (p.name, p.lat, p.lon, p.kind) == ("Gym", 52.0, 13.0, "location")


async def test_transit_fallback_unchanged():
    c = FakeTransitClient()
    assert (await transit_svc(c).resolve("Main Station")).name == "Found"
    assert c.searched == ["Main Station"]
    c2 = FakeTransitClient()
    await transit_svc(c2, with_places=False).resolve("gym")
    assert c2.searched == ["gym"]
