"""Demo mode for screenshots: canned agent, fixed clock and in-process fakes for calendar, transit and Hue.

Active only with ``JARVIS_DEMO=1`` *and* an instance named ``demo`` (``scripts/screenshots/``): any other
instance ignores the variable. Nothing here touches the network; the data it shows is fictional."""

from __future__ import annotations

import os
from datetime import date, datetime, time, timedelta
from typing import Any

ENV = "JARVIS_DEMO"
INSTANCE = "demo"
NOW_TIME = time(9, 41)
"""The demo clock: today, 09:41 (only the time is fixed; the date is the real one)."""


def active(settings: Any) -> bool:
    """True only for ``JARVIS_DEMO=1`` and the instance ``demo``."""
    return os.environ.get(ENV) == "1" and getattr(settings.instance, "name", "") == INSTANCE


def now_fn(settings: Any):
    """Clock for the Today/widget feeds (None: use the real time)."""
    if not active(settings):
        return None
    return lambda: (
        datetime.now()
        .astimezone()
        .replace(hour=NOW_TIME.hour, minute=NOW_TIME.minute, second=0, microsecond=0)
    )


def agent_class(settings: Any, real: type) -> type:
    """The agent class to build: a canned responder in demo mode, else ``real``."""
    return _demo_agent(real) if active(settings) else real


def install(app: Any) -> None:
    """Swap calendar, transit and Hue for fakes (no-op unless demo mode)."""
    if not active(app.settings):
        return
    app.cal_client = DemoCalendar()
    app.transit = DemoTransit()
    if app.home is not None:
        app.home.client = DemoHue()
    router = getattr(app, "router", None)
    if router is not None:
        router.reply_hooks.append(_route_card_hook(router))


# ---- agent --------------------------------------------------------------------------------------

ROUTE_REPLY = "Leave by 10:08 for the design sync; the T2 at 10:14 is 3 min late. Here is the drive."

CANNED = (
    (
        ("shop", "buy", "grocer"),
        "Added to the shopping list. You have 7 items open; Sam already added oat milk.",
    ),
    (("light", "lamp", "scene"), "Done. The living room is on the Relax scene."),
    (("route", "drive", "leave"), ROUTE_REPLY),
    (
        ("french", "learn", "card"),
        "You have 8 cards due and a 12-day streak. A 5-minute session fits before lunch.",
    ),
)
DEFAULT_REPLY = "This is the demo assistant: I answer with canned text and never call a model."


def route_card() -> Any:
    """The fictional route card shown with the canned route answer (and seeded into the chat history)."""
    from .core.interfaces import Card, CardButton

    # an invented drive in the empty South Pacific: a map that loads by accident shows no real place
    pts = [
        (-48.9000, -123.4000), (-48.8960, -123.3860), (-48.8905, -123.3800), (-48.8840, -123.3600),
        (-48.8790, -123.3350), (-48.8750, -123.3080), (-48.8690, -123.2900), (-48.8620, -123.2780),
    ]  # fmt: skip
    data = {
        "origin": "Home",
        "destination": "Studio Larkspur",
        "minutes": 24,
        "delay_min": 3,
        "km": 11.8,
        "leave_by": "10:00",
        "arrive_by": "10:25",
        "start": list(pts[0]),
        "end": list(pts[-1]),
        "points": [list(p) for p in pts],
        "maps_url": "https://example.invalid/route",
    }
    return Card(
        title="🚗 Home → Studio Larkspur",
        subtitle="24 min, 11.8 km (+3 min traffic); leave by 10:00 to arrive by 10:25",
        kind="route",
        buttons=[CardButton("Open in Google Maps", url="https://example.invalid/route")],
        data=data,
    )


def _route_card_hook(router: Any):
    from .core.interfaces import OutgoingMessage

    async def hook(channel: str, chat_id: str, text: str, ids: list[str], user_turn: bool) -> None:
        if user_turn and text == ROUTE_REPLY:
            await router.channels[channel].send(
                OutgoingMessage(chat_id=chat_id, text="🚗 Home → Studio Larkspur: 24 min", card=route_card())
            )

    return hook


def reply_for(prompt: str) -> str:
    low = prompt.lower()
    return next((text for keys, text in CANNED if any(k in low for k in keys)), DEFAULT_REPLY)


def _demo_agent(real: type) -> type:
    from .core.agent import AgentReply

    class DemoAgent(real):  # type: ignore[misc, valid-type]
        async def run(self, session_key, prompt, *, on_text=None, **kw):  # noqa: ANN001, ANN003, ANN201
            text = reply_for(prompt)
            if on_text is not None:
                await on_text(text)
            return AgentReply(text)

        async def oneshot(self, prompt, **kw):  # noqa: ANN001, ANN003, ANN201
            return reply_for(prompt)

        async def summarize_and_reset(self, session_key):  # noqa: ANN001, ANN201
            return None

        def needs_daily_reset(self, session_key, now):  # noqa: ANN001, ANN201
            return False

    return DemoAgent


# ---- calendar, transit ----------------------------------------------------------------------------


class _Tokens:
    def available(self) -> bool:
        return True


class DemoCalendar:
    """Fixed fictional day around the demo clock; read-only."""

    tokens = _Tokens()

    def __init__(self) -> None:
        self.tz = datetime.now().astimezone().tzinfo

    def today(self) -> date:
        return datetime.now(self.tz).date()

    def _at(self, h: int, m: int = 0, days: int = 0) -> datetime:
        d = self.today() + timedelta(days=days)
        return datetime.combine(d, time(h, m), tzinfo=self.tz)

    async def events(self, start: datetime, end: datetime) -> list[Any]:
        from .calendar_g.client import Event

        def ev(i: str, title: str, s: Any, e: Any, loc: str = "") -> Event:
            return Event(f"demo-{i}", "demo", "Alex", title, s, e, loc)

        day = self.today()
        items = [
            ev("1", "Sam's birthday", day, day + timedelta(days=1)),
            ev(
                "2",
                "Design sync",
                self._at(10, 30),
                self._at(11, 30),
                "Studio Larkspur, 12 Wren Lane, Tidewick",
            ),
            ev(
                "3",
                "Lunch with Sam",
                self._at(13),
                self._at(14),
                "Cafe Saffron, 3 Fountain Square, Tidewick",
            ),
            ev("4", "Dentist", self._at(15, 30), self._at(16, 30), "7 Juniper Row, Tidewick"),
            ev("5", "Choir rehearsal", self._at(19), self._at(21), "Old Mill Hall, Tidewick"),
            ev(
                "6",
                "Pottery class",
                self._at(18, days=1),
                self._at(20, days=1),
                "Kiln Yard, Tidewick",
            ),
        ]
        return [e for e in items if _overlaps(e, start, end)]

    async def day(self, d: date) -> list[Any]:
        start = datetime.combine(d, time.min, tzinfo=self.tz)
        return await self.events(start, start + timedelta(days=1))


def _overlaps(e: Any, start: datetime, end: datetime) -> bool:
    if isinstance(e.start, datetime):
        return e.start < end and e.end > start
    return e.start < end.date() and e.end > start.date()


class DemoTransit:
    """Leave-by for the first located event; other attributes the wiring touches are inert."""

    send = None
    driving = None

    async def trip_for_event(self, event: Any) -> Any:
        from .transit.plan import Trip

        if event.id != "demo-2":
            return None
        start = event.start
        return Trip(
            event_id=event.id,
            title=event.title,
            start=start.isoformat(),
            target=(start - timedelta(minutes=5)).isoformat(),
            dest={},
            leave_by=(start - timedelta(minutes=22)).isoformat(),
            line="T2",
            stop="Tidewick Central",
            ride_departure=(start - timedelta(minutes=16)).isoformat(),
            delay_min=3,
        )


# ---- Hue ------------------------------------------------------------------------------------------

_ROOMS = {
    "Living room": ("Relax", "Concentrate", "Energize"),
    "Kitchen": ("Bright", "Dimmed"),
    "Bedroom": ("Nightlight", "Sunset"),
    "Office": ("Concentrate", "Read"),
}
_LIGHTS = {
    "Living room": [
        ("Floor lamp", True, 55, True),
        ("Sofa strip", True, 40, True),
        ("Shelf", False, 0, False),
    ],
    "Kitchen": [("Ceiling", True, 80, False), ("Counter", True, 70, False)],
    "Bedroom": [("Bedside left", False, 0, True), ("Bedside right", False, 0, True)],
    "Office": [("Desk lamp", True, 90, False), ("Ceiling", False, 0, False)],
}


def hue_resources() -> dict[str, list[dict[str, Any]]]:
    res: dict[str, list[dict[str, Any]]] = {
        k: [] for k in ("light", "room", "zone", "scene", "grouped_light", "device")
    }
    all_on = False
    for n, (room, lights) in enumerate(_LIGHTS.items(), 1):
        rid, gid = f"room-{n}", f"group-{n}"
        for i, (name, on, bri, color) in enumerate(lights, 1):
            lid = f"light-{n}-{i}"
            d: dict[str, Any] = {
                "id": lid,
                "metadata": {"name": name},
                "on": {"on": on},
                "dimming": {"brightness": float(bri or 100)},
                "color_temperature": {"mirek_schema": {"mirek_minimum": 153, "mirek_maximum": 500}},
            }
            if color:
                d["color"] = {"xy": {"x": 0.45, "y": 0.41}}
            res["light"].append(d)
        members = [{"rtype": "light", "rid": f"light-{n}-{i}"} for i in range(1, len(lights) + 1)]
        res["room"].append(
            {
                "id": rid,
                "metadata": {"name": room},
                "children": members,
                "services": [{"rtype": "grouped_light", "rid": gid}],
            }
        )
        on = any(x[1] for x in lights)
        all_on = all_on or on
        lit = [x[2] for x in lights if x[1]]
        res["grouped_light"].append(
            {
                "id": gid,
                "owner": {"rtype": "room", "rid": rid},
                "on": {"on": on},
                "dimming": {"brightness": float(sum(lit) / len(lit)) if lit else 0.0},
            }
        )
        for j, scene in enumerate(_ROOMS[room], 1):
            active_ = room == "Living room" and scene == "Relax"
            res["scene"].append(
                {
                    "id": f"scene-{n}-{j}",
                    "metadata": {"name": scene},
                    "group": {"rid": rid, "rtype": "room"},
                    "status": {"active": "static" if active_ else "inactive"},
                }
            )
    res["grouped_light"].append(
        {"id": "group-all", "owner": {"rtype": "bridge_home", "rid": "home-1"}, "on": {"on": all_on}}
    )
    return res


class DemoHue:
    """Stands in for ``HueClient``: canned rooms/lights/scenes; changes are accepted and forgotten."""

    ttl = 0.0

    async def resources(self, force: bool = False) -> dict[str, list[dict[str, Any]]]:
        return hue_resources()

    def cached(self) -> dict[str, list[dict[str, Any]]]:
        return hue_resources()

    def invalidate(self) -> None:
        return None

    async def put(self, rtype: str, rid: str, body: dict[str, Any]) -> None:
        return None

    async def request(self, *a: Any, **kw: Any) -> list[dict[str, Any]]:
        return []

    async def aclose(self) -> None:
        return None
