"""The README picture tools: emulator only, no network, invented data (scripts/screenshots/)."""

from __future__ import annotations

import re
import socket
import sys
from datetime import UTC, date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "screenshots"))

import compose  # noqa: E402
import demo_server  # noqa: E402
import phone  # noqa: E402
import quiet_proxy  # noqa: E402
import seed_demo  # noqa: E402
from demo_time import zone_for_hour  # noqa: E402

from personal_claude_assistant import demo  # noqa: E402
from personal_claude_assistant.kiosk.rooms import RoomStore  # noqa: E402


@pytest.mark.parametrize("serial", ["R5CT1234567", "adb-R5CT-x._adb-tls-connect._tcp", "", "emulator-", "-s"])
def test_a_real_phone_is_refused(serial):
    with pytest.raises(ValueError, match="not an emulator"):
        phone.Phone(serial)


def test_every_adb_call_names_the_emulator(monkeypatch):
    calls = []

    class Done:
        stdout = ""

    monkeypatch.setattr(phone.subprocess, "run", lambda cmd, **kw: calls.append(cmd) or Done())
    p = phone.Phone("emulator-5592")
    p.tap(1, 2)
    p.dark(True)
    assert calls and all(c[1:3] == ["-s", "emulator-5592"] for c in calls)


@pytest.mark.parametrize("hour_now", range(24))
def test_zone_for_hour(hour_now):
    now = datetime(2026, 5, 4, hour_now, 30, tzinfo=UTC)
    name, offset = zone_for_hour(now, 9)
    local = now.astimezone(ZoneInfo(name))
    assert local.hour == 9
    assert local.utcoffset().total_seconds() == offset * 3600


def test_demo_has_no_network(monkeypatch):
    for name in ("connect", "connect_ex"):
        monkeypatch.setattr(socket.socket, name, getattr(socket.socket, name))
    monkeypatch.setattr(socket, "getaddrinfo", socket.getaddrinfo)
    demo_server.block_network()
    with pytest.raises(demo_server.OfflineError):
        socket.getaddrinfo("example.com", 443)
    with socket.socket() as s, pytest.raises(demo_server.OfflineError):
        s.connect(("192.0.2.1", 80))
    with socket.create_server(("127.0.0.1", 0)) as srv, socket.socket() as s:
        s.connect(srv.getsockname())


def test_demo_drops_credentials_and_the_real_home(monkeypatch, tmp_path):
    monkeypatch.setattr(demo_server.os, "environ", {"HOME": "/x", "SOME_API_KEY": "s", "BOT_TOKEN": "s"})
    demo_server.clean_environment(tmp_path)
    env = demo_server.os.environ
    assert env["HOME"] == str(tmp_path / "home")
    assert not {"SOME_API_KEY", "BOT_TOKEN"} & set(env)


def test_route_is_drawn_at_sea():
    """Around the point of the South Pacific that is farthest from any land."""
    data = demo.route_card().data
    points = [data["start"], data["end"], *data["points"]]
    assert all(-49.5 < lat < -48 and -124 < lon < -122.5 for lat, lon in points)


def test_demo_room_is_complete(tmp_path):
    seed_demo.seed_room(tmp_path)
    rooms = RoomStore(tmp_path).rooms()
    assert [r["id"] for r in rooms] == ["living-room"]
    names = {x["metadata"]["name"] for x in demo.hue_resources()["light"]} | set(demo_server.PLUG_WATTS)
    assert {lamp["target"] for lamp in rooms[0]["lamps"]} <= names


async def test_lights_remember_what_was_switched():
    hue = demo_server.StatefulHue(demo.hue_resources())
    await hue.put("grouped_light", "group-2", {"on": {"on": False}})
    lights = {x["id"]: x["on"]["on"] for x in (await hue.resources())["light"]}
    assert not lights["light-2-1"] and lights["light-1-1"]


def test_forecast_covers_a_week():
    days = demo_server.forecast(date(2026, 5, 4))
    assert [d["date"] for d in days][::6] == ["2026-05-04", "2026-05-10"]
    assert all(d["min"] < d["max"] for d in days)


def _ask(proxy_port: int, line: bytes) -> bytes:
    with socket.create_connection(("127.0.0.1", proxy_port), timeout=0.5) as c:
        c.sendall(line + b"\r\n\r\n")
        try:
            return c.recv(100)
        except TimeoutError:
            return b"(nothing)"


def test_proxy_only_knows_the_demo_server():
    import threading

    with socket.create_server(("127.0.0.1", 0)) as srv:
        port = srv.getsockname()[1]

        def answer() -> None:
            conn, _ = srv.accept()
            conn.sendall(conn.recv(1000).split(b"\r\n")[0])
            conn.close()

        threading.Thread(target=answer, daemon=True).start()
        proxy = quiet_proxy.QuietProxy(port)
        url = f"GET http://127.0.0.1:{port}/healthz HTTP/1.1".encode()
        assert _ask(proxy.port, url) == b"GET /healthz HTTP/1.1"
        assert _ask(proxy.port, b"CONNECT tile.example.org:443 HTTP/1.1") == b"(nothing)"
        proxy.close()


def test_steady_frames_and_runs():
    # painted at 0, 0.1 and 1.0 s; at 10 frames per second the second one stays until the third
    picks = compose.steady([5.0, 5.1, 6.0], 0.0, 60, fps=10)
    assert picks[0] == 0 and picks[-1] == 2 and picks.count(1) >= 8
    assert compose.steady([], 0, 5) == []
    red, blue = Image.new("RGB", (4, 4), "red"), Image.new("RGB", (4, 4), "blue")
    assert [n for _, n in compose.runs([red, red.copy(), blue])] == [2, 1]


IMAGES = ROOT / "docs/images"


def test_published_media_stay_small_and_carry_no_metadata():
    videos = {f"{v[0]}.webp" for v in compose.VIDEOS.values()}
    files = [p for p in IMAGES.iterdir() if p.suffix != ".md"]
    assert {p.name for p in files} >= videos
    assert sum(p.stat().st_size for p in files if p.name not in videos) <= compose.MAX_STILLS
    for p in files:
        assert p.stat().st_size <= compose.MAX_FILE, p.name
        with Image.open(p) as im:
            assert not im.getexif() and not {"xmp", "comment", "Software"} & set(im.info), p.name


def test_every_picture_is_described():
    text = (IMAGES / "README.md").read_text(encoding="utf-8")
    files = {p.name for p in IMAGES.iterdir()} - {"README.md"}
    files = {n for n in files if not n.endswith("-still.webp")}
    assert files == set(re.findall(r"`([\w-]+\.(?:webp|png))`", text))


def test_a_video_has_a_still():
    for name, *_ in compose.VIDEOS.values():
        assert (IMAGES / f"{name}-still.webp").is_file(), name
