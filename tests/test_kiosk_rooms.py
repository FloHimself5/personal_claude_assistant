"""Room pictures of the kiosk's lights panel: the private folder, the manifest, the two routes, and the page
(room.js, orbgl.js) as far as it runs without a browser. The room here is made up."""

import json
import re
import shutil
import subprocess
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI
from test_kiosk import clock, pair, parts  # noqa: F401  (fixtures)

from personal_claude_assistant.app_api.api import PREFIX, app_api_router
from personal_claude_assistant.app_api.devices import ROLE_KIOSK
from personal_claude_assistant.app_api.kiosk_routes import KIOSK_ROUTES
from personal_claude_assistant.core.feature import FeatureContext
from personal_claude_assistant.kiosk.feature import KioskRoomsFeature
from personal_claude_assistant.kiosk.rooms import FOLDER, MAX_PICTURE, RoomStore
from personal_claude_assistant.kiosk.web import CSP, WEB

JS_TEST = Path(__file__).parent / "js" / "room_test.js"
MANIFEST = {
    "name": "Garden shed",
    "dusk": "dusk.webp",
    "day": "day.webp",
    "always": [{"image": "lantern.webp"}],
    "lamps": [
        {"light": "Workbench", "image": "bench.webp"},
        {"plug": "Heater", "name": "Heat lamp", "image": "heat.webp", "day_opacity": 0.6},
    ],
}


def make_room(data: Path, room_id="shed", manifest=None, skip=()):
    folder = data / FOLDER / room_id
    folder.mkdir(parents=True)
    m = MANIFEST if manifest is None else manifest
    (folder / "room.json").write_text(json.dumps(m) if isinstance(m, dict) else m)
    for name in ("dusk", "day", "lantern", "bench", "heat"):
        if name not in skip:
            (folder / f"{name}.webp").write_bytes(b"RIFF" + name.encode())
    return folder


def test_a_room_is_described_with_kind_target_and_label(tmp_path):
    make_room(tmp_path)
    (room,) = RoomStore(tmp_path).rooms()
    assert (room["id"], room["name"], room["day"], room["dusk"]) == (
        "shed",
        "Garden shed",
        "day.webp",
        "dusk.webp",
    )
    assert room["always"] == [{"image": "lantern.webp", "day_opacity": 0.4}]
    bench, heat = room["lamps"]
    assert (bench["kind"], bench["target"], bench["name"]) == ("light", "Workbench", "Workbench")
    assert (heat["kind"], heat["target"], heat["name"]) == ("plug", "Heater", "Heat lamp")
    assert str(tmp_path) not in json.dumps(room)


def test_a_plug_can_name_the_power_below_which_its_device_is_off(tmp_path):
    lamps = [{"plug": "TV", "image": "bench.webp", "standby_w": 10}]
    make_room(tmp_path, manifest={**MANIFEST, "lamps": lamps})
    (room,) = RoomStore(tmp_path).rooms()
    assert room["lamps"][0]["standby_w"] == 10


def test_no_folder_means_no_rooms_and_new_rooms_need_no_restart(tmp_path):
    store = RoomStore(tmp_path)
    assert store.rooms() == []
    make_room(tmp_path)
    assert len(store.rooms()) == 1


@pytest.mark.parametrize(
    "manifest",
    [
        "not json",
        {**MANIFEST, "dusk": "../../config.yaml"},
        {**MANIFEST, "lamps": [{"light": "Workbench", "image": "bench.webp", "standby_w": 5}]},
        {**MANIFEST, "dusk": "/etc/passwd"},
        {**MANIFEST, "dusk": "room.json"},
        {**MANIFEST, "dusk": "missing.webp"},
        {**MANIFEST, "script": "x"},
        {**MANIFEST, "lamps": [{"image": "bench.webp"}]},
        {**MANIFEST, "lamps": [{"image": "bench.webp", "light": "A", "plug": "B"}]},
    ],
)
def test_a_broken_manifest_is_ignored_with_a_log_line(tmp_path, caplog, manifest):
    make_room(tmp_path, "bad", manifest)
    make_room(tmp_path, "good")
    assert [r["id"] for r in RoomStore(tmp_path).rooms()] == ["good"]
    assert "'bad' ignored" in caplog.text


def test_only_listed_plain_files_are_served(tmp_path):
    folder = make_room(tmp_path)
    (folder / "secret.webp").write_bytes(b"x")
    outside = tmp_path / "outside.webp"
    outside.write_bytes(b"x")
    store = RoomStore(tmp_path)
    assert store.picture("shed", "bench.webp") == (b"RIFFbench", "image/webp")
    for room, name in (
        ("shed", "secret.webp"),
        ("shed", "room.json"),
        ("shed", "../shed/bench.webp"),
        ("../kiosk_rooms/shed", "bench.webp"),
        ("..", "outside.webp"),
        ("", "bench.webp"),
        ("SHED", "bench.webp"),
    ):
        assert store.picture(room, name) is None, (room, name)
    (folder / "bench.webp").unlink()
    (folder / "bench.webp").symlink_to(outside)  # a link never leads out of the folder
    assert store.picture("shed", "bench.webp") is None and store.rooms() == []


def test_a_linked_room_folder_and_a_huge_picture_are_refused(tmp_path):
    folder = make_room(tmp_path)
    (tmp_path / FOLDER / "link").symlink_to(folder)
    store = RoomStore(tmp_path)
    assert [r["id"] for r in store.rooms()] == ["shed"]
    with (folder / "day.webp").open("wb") as f:
        f.truncate(MAX_PICTURE + 1)
    assert store.rooms() == []


def make_client(ch, devices, clock, tmp_path):  # noqa: F811
    feature = KioskRoomsFeature()
    assert feature.enabled(object())
    feature.build(FeatureContext(None, {}, tmp_path, services={}), object())
    app = FastAPI()
    app.include_router(
        app_api_router(
            ch,
            devices,
            version="1",
            clock=clock,
            wall=clock,
            inbox=tmp_path / "inbox",
            extra_routes=[feature.api_routes],
        )
    )
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")


async def test_routes_answer_a_kiosk_only(parts, clock, tmp_path):  # noqa: F811
    ch, devices = parts
    kiosk, _, _ = pair(devices, "Wall", ROLE_KIOSK)
    phone, _, _ = pair(devices, "Phone")
    make_room(tmp_path)
    picture = f"{PREFIX}/kiosk/rooms/shed/bench.webp"
    async with make_client(ch, devices, clock, tmp_path) as c:
        assert (await c.get(f"{PREFIX}/kiosk/rooms")).status_code == 401
        assert (await c.get(picture)).status_code == 401
        assert (await c.get(picture, headers=phone)).status_code == 403
        r = await c.get(f"{PREFIX}/kiosk/rooms", headers=kiosk)
        assert [x["id"] for x in r.json()["rooms"]] == ["shed"]
        r = await c.get(picture, headers=kiosk)
        assert r.status_code == 200 and r.content == b"RIFFbench"
        assert r.headers["content-type"] == "image/webp" and "no-store" in r.headers["cache-control"]
        assert r.headers["x-content-type-options"] == "nosniff"
        for path in (
            "shed/room.json",
            "shed/..%2f..%2fapp.db",
            "..%2f..%2fapp.db/x.webp",
            "attic/bench.webp",
        ):
            r = await c.get(f"{PREFIX}/kiosk/rooms/{path}", headers=kiosk)
            assert r.status_code in (403, 404), path


async def test_the_app_gets_the_rooms_with_versions_under_home(parts, clock, tmp_path):  # noqa: F811
    ch, devices = parts
    kiosk, _, _ = pair(devices, "Wall", ROLE_KIOSK)
    phone, _, _ = pair(devices, "Phone")
    folder = make_room(tmp_path)
    picture = f"{PREFIX}/home/rooms/shed/bench.webp"
    async with make_client(ch, devices, clock, tmp_path) as c:
        for path in (f"{PREFIX}/home/rooms", picture):
            assert (await c.get(path)).status_code == 401
            assert (await c.get(path, headers=kiosk)).status_code == 403  # has its own routes
        (room,) = (await c.get(f"{PREFIX}/home/rooms", headers=phone)).json()["rooms"]
        assert {k: v for k, v in room.items() if k != "versions"} == RoomStore(tmp_path).rooms()[0]
        assert set(room["versions"]) == {f"{n}.webp" for n in ("dusk", "day", "lantern", "bench", "heat")}
        r = await c.get(picture, headers=phone)
        assert r.status_code == 200 and r.content == b"RIFFbench"
        assert (await c.get(f"{PREFIX}/home/rooms/shed/room.json", headers=phone)).status_code == 404
        (folder / "bench.webp").write_bytes(b"RIFF a new picture")
        (again,) = (await c.get(f"{PREFIX}/home/rooms", headers=phone)).json()["rooms"]
        changed = {n for n, v in again["versions"].items() if v != room["versions"][n]}
        assert changed == {"bench.webp"}


async def test_no_room_installed_is_an_empty_list_for_the_app(parts, clock, tmp_path):  # noqa: F811
    ch, devices = parts
    phone, _, _ = pair(devices, "Phone")
    async with make_client(ch, devices, clock, tmp_path) as c:
        r = await c.get(f"{PREFIX}/home/rooms", headers=phone)
        assert r.status_code == 200 and r.json() == {"rooms": []}


def test_the_room_routes_only_read():
    rooms = {(m, p) for m, p in KIOSK_ROUTES if "/kiosk/rooms" in p}
    assert rooms == {("GET", "/kiosk/rooms"), ("GET", "/kiosk/rooms/{room}/{picture}")}


def test_room_and_orb_logic_pass_under_node():
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    r = subprocess.run([node, str(JS_TEST)], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stdout + r.stderr


def test_the_page_switches_through_the_ordinary_routes_and_shows_pictures_as_blobs():
    room = (WEB / "room.js").read_text()
    app = (WEB / "app.js").read_text()
    assert (
        "fetch(" not in room and "blob:" in CSP and "font-src 'self'" in CSP
    )  # pictures need the token: api()
    hooks = app.split("window.JarvisRoom.create({", 1)[1].split("  });", 1)[0]
    assert "plugPost({ name }, on, confirm)" in hooks and 'post("/home", payload)' in hooks
    assert (
        "s.b.dataset.sure" in room and "stateOf(room, i).critical ? null" in room
    )  # critical plugs: ask, never "All off"


def test_the_new_orb_falls_back_to_the_canvas_orb():
    gl, app = (WEB / "orbgl.js").read_text(), (WEB / "app.js").read_text()
    html = (WEB / "index.html").read_text()
    assert (
        html.index('src="/kiosk/orb.js"')
        < html.index('src="/kiosk/orbgl.js"')
        < html.index('src="/kiosk/app.js"')
    )
    for name in (
        "setState(",
        "setLevel(",
        "setAgents(",
        "setReducedMotion(",
        "setDiameter(",
        "setPaused(",
        "destroy",
    ):
        assert name in gl, name
    assert "webglcontextlost" in gl and 'fail("slow")' in gl and "visibilitychange" in gl
    assert "onFail: canvasOrb" in app and "if (!made) { canvasOrb(); return; }" in app
    assert re.search(r"function pauseOrb\(\).*\$\(\"idle\"\)\.hidden", app)


def test_the_font_ships_with_its_licence():
    assert (WEB / "manrope.woff2").read_bytes()[:4] == b"wOF2"
    assert "SIL Open Font License" in (WEB / "manrope-OFL.txt").read_text()
