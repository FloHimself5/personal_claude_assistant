"""Route card for a checked car route: the app draws a map from `data`, other channels show the text
(with a Google Maps link)."""

from __future__ import annotations

from typing import Any

from ..core.interfaces import Card, CardButton
from .service import DriveResult, route_text

MAPS_LABEL = "Open in Google Maps"


def _ll(p: tuple[float, float]) -> str:
    return f"{p[0]:.5f},{p[1]:.5f}"


def maps_url(start: tuple[float, float], end: tuple[float, float]) -> str:
    return (
        "https://www.google.com/maps/dir/?api=1"
        f"&origin={_ll(start)}&destination={_ll(end)}&travelmode=driving"
    )


def route_key(res: DriveResult) -> tuple[str, str]:
    """Same start/end (to ~100 m) = the same route."""
    return f"{res.start[0]:.3f},{res.start[1]:.3f}", f"{res.end[0]:.3f},{res.end[1]:.3f}"


def route_data(res: DriveResult) -> dict[str, Any]:
    r = res.route
    return {
        "origin": res.origin,
        "destination": res.destination,
        "minutes": max(0, round(r.travel_s / 60)),
        "delay_min": max(0, round(r.delay_s / 60)),
        "km": round(r.length_m / 1000, 1),
        "leave_by": res.leave_by,
        "arrive_by": res.arrive_by,
        "start": [res.start[0], res.start[1]],
        "end": [res.end[0], res.end[1]],
        "points": [[lat, lon] for lat, lon in r.points],
        "maps_url": maps_url(res.start, res.end),
    }


def route_card(res: DriveResult) -> tuple[str, Card]:
    """(fallback text with the Google Maps link, the `route` card)."""
    data = route_data(res)
    title = f"🚗 {res.origin} → {res.destination}"
    sub = route_text(res.route)
    if res.leave_by:
        sub += f"; leave by {res.leave_by} to arrive by {res.arrive_by}"
    text = f"{title}: {sub}\n[{MAPS_LABEL}](<{data['maps_url']}>)"
    card = Card(
        title=title,
        subtitle=sub,
        kind="route",
        buttons=[CardButton(MAPS_LABEL, url=data["maps_url"])],
        data=data,
    )
    return text, card


def destination_card(
    title: str, subtitle: str, end: tuple[float, float], button: str = "Walk there"
) -> tuple[str, Card]:
    """`route` card with only a destination marker (no TomTom route): Google Maps walking directions
    from wherever the user is. `start` repeats `end`; `minutes`/`km` are 0 so the app shows no summary."""
    url = f"https://www.google.com/maps/dir/?api=1&destination={_ll(end)}&travelmode=walking"
    data = {
        "origin": "",
        "destination": title,
        "minutes": 0,
        "delay_min": 0,
        "km": 0,
        "leave_by": "",
        "arrive_by": "",
        "start": [end[0], end[1]],
        "end": [end[0], end[1]],
        "points": [],
        "maps_url": url,
    }
    card = Card(
        title=title, subtitle=subtitle, kind="route", buttons=[CardButton(button, url=url)], data=data
    )
    return f"{title}: {subtitle}\n[{button}](<{url}>)", card
