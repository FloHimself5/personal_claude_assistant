"""Zones (named circles), distance math and the enter/leave diff."""

from __future__ import annotations

import math
from dataclasses import dataclass

EARTH_M = 6_371_000.0


@dataclass(frozen=True)
class Zone:
    name: str
    lat: float
    lon: float
    radius_m: float
    source: str = "config"  # "user" (saved via chat) | "config" | "owntracks" (phone region)


def distance_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * EARTH_M * math.asin(min(1.0, math.sqrt(a)))


def inside(zones: list[Zone], lat: float, lon: float) -> set[str]:
    return {z.name for z in zones if distance_m(lat, lon, z.lat, z.lon) <= z.radius_m}


def diff(before: set[str], after: set[str]) -> tuple[list[str], list[str]]:
    """(entered, left), each sorted."""
    return sorted(after - before), sorted(before - after)


def fmt_distance(m: float) -> str:
    return f"{m:.0f} m" if m < 1000 else f"{m / 1000:.1f} km"


_FILLER = {
    "the",
    "my",
    "to",
    "at",
    "mein",
    "meine",
    "meinem",
    "meinen",
    "dem",
    "der",
    "die",
    "das",
    "zum",
    "zur",
    "ins",
    "im",
    "in",
    "zu",
}
_FOLD = str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss"})


def _place_key(text: str) -> str:
    """Lowercase, umlauts folded, filler words (the, my, zum, ins...) dropped, plural 's' cut."""
    words = [w for w in "".join(c if c.isalnum() else " " for c in text.lower().translate(_FOLD)).split()]
    kept = [w for w in words if w not in _FILLER] or words
    key = " ".join(kept)
    return key[:-1] if len(key) > 3 and key.endswith("s") else key


def match_zone(zones: list[Zone], query: str) -> Zone | None:
    """The zone whose name equals `query` after normalising (exact or near-exact, never fuzzy)."""
    key = _place_key(query)
    return next((z for z in zones if key and _place_key(z.name) == key), None) if query.strip() else None
