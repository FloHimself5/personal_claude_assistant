#!/usr/bin/env python3
"""Run the fictional ``demo`` instance for pictures and videos: no model, no network, invented data only.

    uv run python scripts/screenshots/demo_server.py     # after seed_demo.py; make_media.py runs both

Starts the real server with ``JARVIS_DEMO=1`` (see ``personal_claude_assistant/demo.py``) and, in this
process only, adds what the pictures need on top: invented weather and departures, plugs and lights that
remember their state, answers that arrive word by word, and two sub-agent requests waiting in the inbox.
Every connection that does not stay on this machine is refused, so a picture can never show live data."""

from __future__ import annotations

import asyncio
import os
import socket
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

LOCAL_HOSTS = {"", "localhost", "127.0.0.1", "::1", "0.0.0.0"}
SECRET_SUFFIXES = ("_TOKEN", "_KEY", "_SECRET", "_PASSWORD", "_PROXY", "_proxy")
WORD_DELAY = 0.09
ASK_NOW = "ask-now"
"""Once this file is in the data folder, two questions wait in the inbox and the orb turns amber."""
SPOKEN = "What can I cook tonight?"
THINK_DELAY = 1.1

ANSWERS = (
    (
        ("dinner", "cook", "eat tonight"),
        "Chickpea spinach curry. The spinach should be used in the next three days, and everything else is "
        "in the pantry. It takes about 30 minutes.",
    ),
    (("umbrella", "weather", "rain"), "No, it stays dry until the evening."),
)
"""Checked before the answers in ``demo.py``."""


class OfflineError(OSError):
    """The demo tried to leave this machine."""


def is_local(host: Any) -> bool:
    if isinstance(host, bytes):
        host = host.decode("ascii", "replace")
    return host is None or str(host) in LOCAL_HOSTS


def block_network() -> None:
    """Refuse name lookups and connections that leave this machine (unix sockets and loopback stay)."""
    lookup, connect, connect_ex = socket.getaddrinfo, socket.socket.connect, socket.socket.connect_ex

    def check(sock: socket.socket, address: Any) -> None:
        if sock.family in (socket.AF_INET, socket.AF_INET6) and not is_local(address[0]):
            raise OfflineError("the demo instance has no network")

    def safe_lookup(host: Any, *a: Any, **kw: Any) -> Any:
        if not is_local(host):
            raise OfflineError("the demo instance has no network")
        return lookup(host, *a, **kw)

    def safe_connect(self: socket.socket, address: Any) -> Any:
        check(self, address)
        return connect(self, address)

    def safe_connect_ex(self: socket.socket, address: Any) -> Any:
        check(self, address)
        return connect_ex(self, address)

    socket.getaddrinfo = safe_lookup
    socket.socket.connect = safe_connect  # type: ignore[method-assign]
    socket.socket.connect_ex = safe_connect_ex  # type: ignore[method-assign]


# ---- invented weather and departures -------------------------------------------------------------

SKIES = ("partly cloudy", "clear", "rain", "cloudy", "partly cloudy", "clear", "rain")
TEMPS = ((6, 14), (7, 16), (8, 12), (6, 11), (5, 13), (6, 15), (7, 12))
RAIN = (10, 0, 80, 30, 20, 5, 70)


def weather_today() -> dict[str, Any]:
    lo, hi = TEMPS[0]
    return {"city": "Tidewick", "min": lo, "max": hi, "rain_pct": RAIN[0], "sky": SKIES[0]}


def _temp(h: int, lo: int, hi: int) -> int:
    return round(lo + (hi - lo) * max(0.0, 1 - abs(h - 15) / 10))


def forecast(start: date) -> list[dict[str, Any]]:
    return [
        {
            "date": (start + timedelta(days=i)).isoformat(),
            "min": lo,
            "max": hi,
            "rain_pct": RAIN[i],
            "sky": SKIES[i],
            "hourly": [
                {"time": f"{h:02d}:00", "temp": _temp(h, lo, hi), "rain_pct": RAIN[i]}
                for h in range(0, 24, 3)
            ],
        }
        for i, (lo, hi) in enumerate(TEMPS)
    ]


def hourly() -> list[dict[str, Any]]:
    lo, hi = TEMPS[0]
    return [{"h": h, "temp": _temp(h, lo, hi), "rain": RAIN[0], "wind": 9} for h in range(24)]


def patch_weather() -> None:
    from personal_claude_assistant.app_api import today as today_mod
    from personal_claude_assistant.wiring import features as wf

    def fixed(value: Any) -> Any:
        async def get() -> Any:
            return value()

        return lambda *a, **kw: get

    wf._weather_fn = fixed(weather_today)
    wf._forecast_fn = fixed(lambda: forecast(date.today()))
    wf._hourly_fn = fixed(hourly)
    real = today_mod.TodayFeed

    class DemoTodayFeed(real):  # type: ignore[misc, valid-type]  # demo.py leaves the weather out of My day
        def __init__(self, **kw: Any) -> None:
            super().__init__(**{**kw, "weather": fixed(weather_today)()})

    today_mod.TodayFeed = DemoTodayFeed  # type: ignore[misc]


def departures(now: datetime) -> list[Any]:
    rows = (
        ("T2", "Kestrel Hill", 4, 3),
        ("T5", "Old Pier", 7, 0),
        ("T2", "Lantern Street", 12, 0),
        ("14", "Heron Lake", 15, 1),
        ("T5", "Gull Wharf", 18, 0),
        ("T2", "Kestrel Hill", 24, 0),
    )
    return [
        SimpleNamespace(
            when=now + timedelta(minutes=m), line=line, direction=to, delay_min=late, cancelled=False
        )
        for line, to, m, late in rows
    ]


def patch_transit(demo: Any) -> None:
    async def home_stop(self: Any) -> Any:
        return SimpleNamespace(id="demo-stop", name="Wren Lane")

    async def next_departures(stop: str, n: int) -> list[Any]:
        return departures(datetime.now().astimezone())[:n]

    demo.DemoTransit.home_stop = home_stop
    demo.DemoTransit.client = SimpleNamespace(departures=next_departures)


# ---- lights and plugs that remember their state --------------------------------------------------


class StatefulHue:
    """Keeps switched lights in memory, so a tile or a page shows what was just tapped."""

    ttl = 0.0

    def __init__(self, resources: dict[str, list[dict[str, Any]]]) -> None:
        self.res = resources

    async def resources(self, force: bool = False) -> dict[str, list[dict[str, Any]]]:
        return self.res

    def cached(self) -> dict[str, list[dict[str, Any]]]:
        return self.res

    def invalidate(self) -> None:
        return None

    def _lights_of(self, owner: dict[str, Any]) -> list[dict[str, Any]]:
        if owner.get("rtype") == "bridge_home":
            return self.res["light"]
        room = next(r for r in self.res["room"] if r["id"] == owner["rid"])
        ids = {c["rid"] for c in room["children"]}
        return [x for x in self.res["light"] if x["id"] in ids]

    async def put(self, rtype: str, rid: str, body: dict[str, Any]) -> None:
        hit = next((x for x in self.res.get(rtype, []) if x["id"] == rid), None)
        if hit is None:
            return
        if rtype == "scene":
            for s in self.res["scene"]:
                if s["group"]["rid"] == hit["group"]["rid"]:
                    s["status"] = {"active": "static" if s is hit else "inactive"}
            return
        targets = [hit, *(self._lights_of(hit["owner"]) if rtype == "grouped_light" else [])]
        for target in targets:
            for key in ("on", "dimming"):
                if key in body:
                    target.setdefault(key, {}).update(body[key])
        for g in self.res["grouped_light"]:
            g["on"] = {"on": any(x["on"]["on"] for x in self._lights_of(g["owner"]))}

    async def request(self, *a: Any, **kw: Any) -> list[dict[str, Any]]:
        return []

    async def aclose(self) -> None:
        return None


PLUG_WATTS = {"Washing machine": 412.0, "Desk": 38.5, "Coffee machine": 0.0, "Reading lamp": 11.2}


class DemoPlug:
    def __init__(self, name: str) -> None:
        self.watts = PLUG_WATTS.get(name, 20.0)
        self.on = self.watts > 0

    async def status(self) -> Any:
        from personal_claude_assistant.plugs.shelly import PlugStatus

        return PlugStatus(
            on=self.on, power_w=self.watts if self.on else 0.0, voltage_v=230.0, energy_wh=1840.0
        )

    async def set(self, on: bool) -> None:
        self.on = on

    async def toggle(self) -> None:
        self.on = not self.on

    async def aclose(self) -> None:
        return None


def bright(res: dict[str, list[dict[str, Any]]]) -> dict[str, list[dict[str, Any]]]:
    """The living room's lamps at full level: the room picture dims a lamp's light with its brightness."""
    for x in res["light"]:
        if x["id"].startswith("light-1-"):
            x["dimming"]["brightness"] = 100.0
    return res


def patch_home(demo: Any) -> None:
    from personal_claude_assistant.plugs.service import PlugService

    demo.DemoHue = lambda: StatefulHue(bright(demo.hue_resources()))
    PlugService._client = lambda self, d: self._clients.setdefault(d.name, DemoPlug(d.name))  # type: ignore


# ---- answers -------------------------------------------------------------------------------------


def answer(prompt: str, fallback: Any) -> str:
    low = prompt.lower()
    hit = next((text for keys, text in ANSWERS if any(k in low for k in keys)), None)
    return hit or fallback(prompt)


def patch_agent(demo: Any) -> None:
    base, fallback = demo._demo_agent, demo.reply_for

    def make(real: type) -> type:
        from personal_claude_assistant.core.agent import AgentReply

        class StreamingDemoAgent(base(real)):  # type: ignore[misc]
            async def run(self, session_key, prompt, *, on_text=None, **kw):  # noqa: ANN001, ANN003, ANN201
                text = answer(prompt, fallback)
                await asyncio.sleep(THINK_DELAY)
                if on_text is not None and "kiosk" not in session_key:  # its page keeps the first piece only
                    words = text.split(" ")
                    for i in range(1, len(words) + 1):
                        await on_text(" ".join(words[:i]))
                        await asyncio.sleep(WORD_DELAY)
                return AgentReply(text)

        return StreamingDemoAgent

    demo._demo_agent = make


# ---- what waits in the inbox ---------------------------------------------------------------------


def register_requests() -> None:
    """A feature that posts one approval and one question with live buttons when ``ASK_NOW`` appears."""
    from personal_claude_assistant.core.feature import Feature
    from personal_claude_assistant.core.features_registry import register
    from personal_claude_assistant.core.notice import make_notice
    from personal_claude_assistant.delegation.phrasing import (
        approval_detail,
        approval_options,
        approval_text,
    )

    class DemoRequests(Feature):
        name = "demo_requests"

        def enabled(self, cfg: Any) -> bool:
            return True

        def build(self, ctx: Any, cfg: Any) -> Any:
            self.channel = ctx.channels["app"]
            return self

        def background(self) -> list[Any]:
            return [self.post]

        async def _ask(self, kind: str, title: str, body: str, detail: str, options: list[str]) -> None:
            async def on_choice(label: str) -> None:
                return None

            notice = make_notice("needs_you", open="chat", title=title, body=body, inbox=kind)
            await self.channel.send_actions(
                self.channel.chat_id, f"{title}\n{detail}", options, on_choice, once=True, notice=notice
            )

        async def post(self, stop: asyncio.Event) -> None:
            while not (Path(os.environ["JARVIS_HOME"]) / "data" / ASK_NOW).exists():  # only for some pictures
                if stop.is_set():
                    return
                await asyncio.sleep(0.5)
            tool = "mcp__mail__send_message"
            mail = {"to": "bookings@example.com", "subject": "Two nights in May, quiet room"}
            title, body = approval_text("Trip research", tool, mail, "en")
            options = list(approval_options("en"))
            await self._ask("approval", title, body, approval_detail(tool, mail, "en"), options)
            which = "Which weekend works for Port Alder?"
            await self._ask(
                "question", "Trip research has a question", which, which, ["May 8-11", "May 15-18"]
            )
            await stop.wait()

    register(DemoRequests)


def patch_voice() -> None:
    """Whatever the microphone hears (a hum, capture_web.py) was this question."""
    from personal_claude_assistant.media import transcribe

    async def heard(self: Any, path: Path, language: str | None = None) -> str:
        await asyncio.sleep(0.4)
        return SPOKEN

    transcribe.WhisperTranscriber.transcribe = heard  # type: ignore[method-assign]
    transcribe.FasterWhisperTranscriber.transcribe = heard  # type: ignore[method-assign]


def clean_environment(root: Path, name: str = "demo") -> None:
    """No credentials from the calling shell, and a HOME without this person's usage logs and logins."""
    for name in [n for n in os.environ if n.endswith(SECRET_SUFFIXES)]:
        del os.environ[name]
    fake_home = root / "home"
    fake_home.mkdir(parents=True, exist_ok=True)
    os.environ.update(
        JARVIS_DEMO="1", JARVIS_HOME=str(root / "instances" / name), HOME=str(fake_home), PYTHONUTF8="1"
    )


def main() -> None:
    root = Path(os.environ.get("JARVIS_ROOT") or "/nonexistent")
    if not (root / "instances" / "demo" / "config.yaml").is_file():
        sys.exit("set JARVIS_ROOT to a folder prepared by seed_demo.py (make_media.py does both)")
    partner = sys.argv[1:] == ["--partner"]
    clean_environment(root, "sam" if partner else "demo")
    block_network()

    from personal_claude_assistant import demo
    from personal_claude_assistant.main import run

    if partner:  # an empty instance next to the demo, only for the admin console
        sys.argv = ["assistant", "--instance", "sam"]
        run()
        return
    patch_voice()
    patch_weather()
    patch_transit(demo)
    patch_home(demo)
    patch_agent(demo)
    register_requests()
    sys.argv = ["assistant", "--instance", "demo"]
    run()


if __name__ == "__main__":
    main()
