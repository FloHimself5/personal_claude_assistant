"""The household's own Jarvis (instances/household.py) and everybody's to-dos on its display (todos/wall.py):
three instances in a temporary root, alex (admin), sam (user) and home (household)."""

from __future__ import annotations

import asyncio
import json
import os
import sqlite3
from datetime import datetime, timedelta

import httpx
import pytest
import yaml

from personal_claude_assistant.app_api.devices import DeviceStore
from personal_claude_assistant.config import Settings, load_settings
from personal_claude_assistant.core.kiosk import KIOSK_TOOLS
from personal_claude_assistant.household import privacy
from personal_claude_assistant.instances import cli, household, registry
from personal_claude_assistant.instances.registry import Instance
from personal_claude_assistant.instances.shared import members, shared_dir
from personal_claude_assistant.todos.store import TodoStore
from personal_claude_assistant.todos.wall import (
    GONE_S,
    HEARTBEAT_S,
    OLD_S,
    Publisher,
    WallReader,
    badges,
    fair,
    initials,
)
from personal_claude_assistant.wiring.assemble import build_agent
from personal_claude_assistant.wiring.core import build_core
from personal_claude_assistant.wiring.run import run_app
from personal_claude_assistant.wiring.tools import build_tools
from tests.test_app_boot import FakeUvicornServer, route_paths

NOW = datetime.now().replace(hour=10, minute=0, second=0, microsecond=0)
ALEX = {
    "instance": {"name": "alex"},
    "dashboard": {"public_url": "https://jarvis.example.net"},
    "notifications": {"language": "de"},
    "routines": {"timezone": "Europe/Berlin", "weather": {"city": "Musterstadt"}},
    "transit": {"enabled": True, "home": "Musterplatz"},
    "agent": {"model": "sonnet"},
    "smarthome": {
        "enabled": True,
        "aliases": {"TV lights": ["Lamp One", "Floor Spot"]},
        "auto": {"enabled": True},
    },
    "plugs": {
        "enabled": True,
        "devices": [
            {
                "name": "Kettle",
                "host": "192.0.2.7",
                "password_env": "KETTLE_PASSWORD",
                "aliases": ["Tea"],
                "gen": 3,
            }
        ],
        "alerts": [{"plug": "Kettle", "enabled": True}],
    },
    "kiosk": {"guest_wifi": {"ssid": "Guests", "password": "correct-horse"}},
    "party": {"enabled": True, "plugs": ["Kettle"], "seconds": 3, "hue": {"lights": ["Lamp One"]}},
    "calendar": {"enabled": True},
    "mail_listener": {"enabled": False},
    "health": {"enabled": True},
}


def day(n: int) -> str:
    return f"{NOW + timedelta(days=n):%Y-%m-%d}"


@pytest.fixture
def root(tmp_path, monkeypatch):
    root = tmp_path / "root"
    user_home = tmp_path / "userhome"
    user_home.mkdir()
    monkeypatch.setenv("HOME", str(user_home))
    monkeypatch.setenv("USERPROFILE", str(user_home))
    monkeypatch.setenv("JARVIS_ROOT", str(root))
    monkeypatch.delenv("JARVIS_HOME", raising=False)
    for name in ("alex", "sam"):
        (root / "instances" / name / "data").mkdir(parents=True)
        (root / "instances" / name / "config.yaml").write_text("{}")
    alex = root / "instances" / "alex"
    (alex / "config.yaml").write_text(yaml.safe_dump(ALEX))
    (alex / ".env").write_text("DISCORD_TOKEN=private-token\nKETTLE_PASSWORD=steam\n")
    room = alex / "data" / "kiosk_rooms" / "living"
    room.mkdir(parents=True)
    (room / "room.json").write_text("{}")
    people = [
        Instance("alex", 8787, "#2266cc", person="Alex", role="admin"),
        Instance("sam", 8788, "#cc6622", person="Sam", role="user"),
    ]
    registry.save(people, root, shared={"kitchen": ["alex", "sam"], "us": ["alex", "sam"]}, admin="alex")
    return root


@pytest.fixture
def home(root):
    assert cli.main(["new", "home", "--household", "--like", "alex", "--no-service"]) == 0
    assert cli.main(["share", "wall", "alex", "sam", "home", "--apply"]) == 0
    return root / "instances" / "home"


@pytest.fixture
def wall(root, home):
    stores = {n: TodoStore(root / "instances" / n / "data" / "state.db") for n in ("alex", "sam")}
    pubs = {
        n: Publisher(n, root, lambda s=s: s.list("open", now=NOW), root / "instances" / n / "data" / "w.json")
        for n, s in stores.items()
    }

    def publish(now=NOW):
        for n, p in pubs.items():
            p.tick(now)
            if p.show:
                os.utime(file_of(root, n), (now.timestamp(), now.timestamp()))

    yield stores, pubs, WallReader("home", root), publish
    for s in stores.values():
        s.close()


def file_of(root, name):
    return root / "shared" / "wall" / "cache" / f"todos-{name}.json"


# ---- creating it ---------------------------------------------------------------------------------------


def test_one_command_takes_over_the_home_and_nothing_about_the_person(root, home, capsys):
    raw = yaml.safe_load((home / "config.yaml").read_text())
    assert raw["instance"] == {"household": True}
    assert raw["routines"]["weather"]["city"] == "Musterstadt" and raw["transit"]["home"] == "Musterplatz"
    assert raw["plugs"] == {"devices": ALEX["plugs"]["devices"]}  # not its alerts: they would come twice
    assert raw["smarthome"] == {"aliases": ALEX["smarthome"]["aliases"]}
    assert raw["kiosk"]["guest_wifi"]["ssid"] == "Guests" and raw["party"] == ALEX["party"]
    assert raw["agent"] == {"model": "sonnet"}  # the one that answers at the kiosk today
    assert raw["dashboard"]["public_url"] == "https://jarvis.example.net:8789"
    assert not {"calendar", "health", "mail_listener", "channels"} & set(raw)
    assert (home / ".env").read_text() == "KETTLE_PASSWORD=steam\n"
    assert (home / "data" / "kiosk_rooms" / "living" / "room.json").is_file()
    if os.name == "posix":
        assert (home.stat().st_mode & 0o777, (home / "config.yaml").stat().st_mode & 0o777) == (0o700, 0o600)
    inst = registry.find("home", root)
    assert inst.household and registry.role_of("home", root) == "household"
    assert registry.load_shared(root)["kitchen"] == ["alex", "sam", "home"]  # joined, nothing moved
    assert "home" not in registry.load_shared(root)


def test_it_is_nobody(root, home, monkeypatch, capsys):
    assert [i.name for i in registry.load_people(root)] == ["alex", "sam"]
    shared = registry.load_shared(root)
    registry.save(registry.load(root), root, shared={**shared, "us": ["alex", "sam", "home"]})  # by hand
    assert members("us", root) == ["alex", "sam"] and shared_dir("us", "home", root) is None
    assert members("kitchen", root) == ["alex", "sam", "home"]
    for point in ("us", "messages", "expenses", "mealplan", "contracts"):
        assert cli.main(["share", point, "alex", "home", "--apply"]) == 2
    assert "belongs to nobody" in capsys.readouterr().out
    assert cli.main(["role", "home", "admin"]) == 1 and registry.role_of("home", root) == "household"
    assert cli.main(["app-release", "home"]) == 1
    monkeypatch.setenv("JARVIS_HOME", str(root / "instances" / "sam"))
    settings = load_settings()
    me, people, shares = privacy.share_facts(settings)
    assert people == {"alex": "Alex", "sam": "Sam"} and shares["kitchen"] == ["alex"]


def test_without_an_admin_in_the_registry_it_still_gets_no_rights(root, home, monkeypatch):
    items = [i for i in registry.load(root) if i.name == "home"]
    registry.save(items, root, admin="")
    monkeypatch.setenv("JARVIS_HOME", str(home))
    assert registry.admin_instance(root) is None
    assert load_settings().instance.role == "user"
    (root / "instances.yaml").write_text("instances: [")  # damaged: its own config still says what it is
    s = load_settings()
    assert s.instance.household and s.instance.role == "user" and not s.calendar.enabled


def test_share_wall_needs_the_household(root, capsys):
    assert cli.main(["share", "wall", "alex", "sam", "--apply"]) == 2
    assert "new home --household" in capsys.readouterr().out


def test_removing_it_ends_the_wall(root, home, wall):
    stores, pubs, _, publish = wall
    stores["alex"].add("Water the plants", due=day(0), source="chat")
    publish()
    assert file_of(root, "alex").is_file()
    assert cli.main(["remove", "home"]) == 0
    assert all("home" not in names for names in registry.load_shared(root).values())
    pubs["alex"].tick(NOW)
    assert not file_of(root, "alex").exists() and not pubs["alex"].available


def test_no_setting_can_add_to_the_profile(root, home, monkeypatch):
    everything = {
        name: {"enabled": True}
        for name, f in type(load_settings(home / "config.yaml")).model_fields.items()
        if "enabled" in getattr(f.annotation, "model_fields", {})
    }
    raw = yaml.safe_load((home / "config.yaml").read_text())
    (home / "config.yaml").write_text(
        yaml.safe_dump({**everything, **raw, "agent": {"builtin_tools": ["Bash"]}})
    )
    (home / "admin.overrides.yaml").write_text("calendar.enabled: true\nnotes.enabled: true\n")
    monkeypatch.setenv("JARVIS_HOME", str(home))
    s = load_settings()
    on = {
        name
        for name, f in type(s).model_fields.items()
        if "enabled" in getattr(f.annotation, "model_fields", {}) and getattr(s, name).enabled
    }
    assert on <= {
        "dashboard", "app", "kitchen", "smarthome", "transit", "plugs", "party", "media", "tts",
        "device_actions", "backup",
    }  # fmt: skip
    assert s.agent.builtin_tools == [] and not s.agent.web.enabled and not s.app.app_update.enabled
    assert not s.plugs.alerts and not s.smarthome.auto.enabled and s.messages.db is None


# ---- the wall ------------------------------------------------------------------------------------------


def _fill(stores):
    stores["alex"].add("Water the plants", due=day(-1), source="app")
    stores["alex"].add("Take out the bins", due=day(0), source="chat")
    stores["sam"].add("Book the table", due=day(0), source="chat")
    for s in stores.values():
        s.add("Secret present", due=day(0), source="app", project="Private")
        s.accept(s.add("Answer the landlord", due=day(0), source="mail_auto").id)
        s.add("Pay the electricity", due=day(0), source="app", kind="bill")
        s.add("Secret of last week", due=day(-9), source="app", project="privat")
        s.add("Not due yet", due=day(4), source="chat")


HIDDEN = ("Secret", "landlord", "electricity", "Not due")


def test_both_peoples_todos_with_their_badge_and_nothing_private(root, wall):
    stores, _, reader, publish = wall
    _fill(stores)
    publish()
    view = reader.view(NOW)
    who = [(view["people"][i["who"]]["badge"], i["text"], i["overdue"]) for i in view["items"]]
    assert who == [
        ("A", "Water the plants", True),
        ("A", "Take out the bins", False),
        ("S", "Book the table", False),
    ]
    assert [(p["name"], p["color"]) for p in view["people"]] == [("Alex", "#2266cc"), ("Sam", "#cc6622")]
    assert (view["today"], view["more"], view["slipped"]) == (3, 0, 0)
    text = reader.text(NOW)
    assert text.splitlines() == [
        "- Alex: Water the plants (overdue)",
        "- Alex: Take out the bins (today)",
        "- Sam: Book the table (today)",
    ]
    files = "".join(file_of(root, n).read_text() for n in ("alex", "sam"))
    for word in HIDDEN:
        assert word not in files and word not in text and word not in json.dumps(view)
    published = json.loads(file_of(root, "sam").read_text())
    assert published == {
        "due": [{"text": "Book the table", "due": day(0)}],
        "due_total": 1,
        "slipped": [],
        "slipped_total": 0,
    }
    if os.name == "posix":
        assert file_of(root, "sam").stat().st_mode & 0o777 == 0o600


def test_done_changed_or_made_private_is_gone_with_the_next_look(root, wall):
    stores, _, reader, publish = wall
    _fill(stores)
    publish()
    bins = next(t for t in stores["alex"].list() if t.text == "Take out the bins")
    table = next(t for t in stores["sam"].list() if t.text == "Book the table")
    stores["alex"].update(bins.id, status="done")
    stores["sam"].update(table.id, project="private")
    publish()
    assert [i["text"] for i in reader.view(NOW)["items"]] == ["Water the plants"]
    assert "bins" not in file_of(root, "alex").read_text() and "table" not in file_of(root, "sam").read_text()


def test_switching_off_deletes_the_lines_at_once(root, wall):
    stores, pubs, reader, publish = wall
    _fill(stores)
    publish()
    pubs["sam"].set_show(False)
    assert not file_of(root, "sam").exists()
    view = reader.view(NOW)
    assert {i["who"] for i in view["items"]} == {0} and view["today"] == 2
    assert "Sam" not in reader.text(NOW)
    pubs["sam"].tick(NOW)
    assert not file_of(root, "sam").exists()
    pubs["sam"].set_show(True)
    assert file_of(root, "sam").exists()
    pubs["sam"].prefs.write_text("{broken")  # not readable: rather nothing than something unwanted
    pubs["sam"].tick(NOW)
    assert not file_of(root, "sam").exists()


def test_only_members_show_and_only_the_household_reads(root, wall):
    stores, pubs, reader, publish = wall
    _fill(stores)
    publish()
    assert WallReader("sam", root).view(NOW)["items"] == []  # a person's instance is no reader
    assert cli.main(["share", "wall", "alex", "home", "--apply"]) == 0
    view = reader.view(NOW)  # sam's file still lies there for a moment
    assert {i["text"] for i in view["items"]} == {"Water the plants", "Take out the bins"}
    assert view["people"] == [] and all("who" not in i for i in view["items"])  # one person: no badge
    assert reader.text(NOW).startswith("- Water the plants")
    pubs["sam"].tick(NOW)
    assert not file_of(root, "sam").exists()
    items = registry.load(root)
    items[0].enabled = False
    registry.save(items, root)
    assert reader.view(NOW)["items"] == []


def test_a_jarvis_that_is_down_is_marked_and_then_left_out(root, wall):
    stores, pubs, reader, publish = wall
    _fill(stores)
    publish()
    for name, age in (("sam", OLD_S + 60), ("alex", 0)):
        t = NOW.timestamp() - age
        os.utime(file_of(root, name), (t, t))
    view = reader.view(NOW)
    since = f"{NOW - timedelta(seconds=OLD_S + 60):%H:%M}"
    assert view["old"] == [{"name": "Sam", "since": since}]
    assert [p["since"] for p in view["people"]] == [None, since]
    assert f"Sam's to-dos are from {since}" in reader.text(NOW)
    t = NOW.timestamp() - GONE_S - 60
    os.utime(file_of(root, "sam"), (t, t))
    view = reader.view(NOW)
    assert view["old"] == [] and view["today"] == 2
    later = NOW + timedelta(seconds=HEARTBEAT_S + 1)
    pubs["sam"].tick(later)  # it is back: nothing changed, only the time stamp
    assert reader.view(datetime.now())["old"] == [] or file_of(root, "sam").stat().st_mtime > t


def test_many_todos_are_shared_out_fairly_with_one_count(root, wall):
    stores, _, reader, publish = wall
    for n in range(12):
        stores["alex"].add(f"Chore number {n}", due=day(-1), source="chat")
    for n in range(4):
        stores["sam"].add(f"Errand number {n}", due=day(0), source="chat")
    stores["alex"].add("Long forgotten", due=day(-9), source="chat")
    publish()
    view = reader.view(NOW)
    assert [i["who"] for i in view["items"]] == [0, 0, 0, 0, 1, 1, 1]
    assert (view["today"], view["more"]) == (16, 9)
    # one base everywhere: the number = listed + more, on the page and spoken; slipped ones are apart
    assert view["today"] == len(view["items"]) + view["more"] == 7 + 9
    assert view["slipped"] == 1 and view["slipped_items"] == ["Long forgotten"] and view["slipped_who"] == [0]
    assert reader.text(NOW).splitlines()[-2:] == ["and 9 more due", "1 slipped (more than 3 days late)"]
    rows = [{"who": w} for w in (0, 0, 0, 1, 2)]
    assert [r["who"] for r in fair(rows, 3)] == [0, 1, 2] and fair(rows, 9) == rows


def test_a_damaged_or_foreign_file_shows_nothing_wrong(root, wall):
    _, _, reader, publish = wall
    publish()
    f = file_of(root, "sam")
    for text in ("[]", "{", '{"due": [1, {"text": 5}, {"text": "x", "due": "soon"}], "due_total": "9"}'):
        f.write_text(text)
        os.utime(f, (NOW.timestamp(), NOW.timestamp()))
        assert reader.view(NOW)["items"] == [] and reader.view(NOW)["today"] == 0
    f.write_text(json.dumps({"due": [{"text": "y" * 500, "due": day(0)}] * 50, "due_total": 10**9}))
    os.utime(f, (NOW.timestamp(), NOW.timestamp()))
    view = reader.view(NOW)
    assert len(view["items"]) == 7 and len(view["items"][0]["text"]) == 60 and view["today"] == 999


def test_badges_tell_people_apart_without_the_colour():
    assert initials(["Alex", "Sam"]) == ["A", "S"]
    assert initials(["Alex", "Alina"]) == ["Ae", "Ai"]
    assert initials(["Alex", "Alex"]) == ["A1", "A2"]
    assert initials(["Jo", "Jona"])[0] != initials(["Jo", "Jona"])[1]
    assert initials(["Özlem", "?"]) == ["Ö", "?"]
    a, b = badges([("Alex", "#2266cc"), ("Sam", "#2467cc")])  # nearly the same colour: the second changes
    assert a.color == "#2266cc" and b.color != "#2467cc"
    assert badges([("Alex", ""), ("Sam", "red")])[0].color.startswith("#")
    assert badges([("Kim", "#ffee88")])[0].ink == "#10151c" and a.ink == "#ffffff"


def test_backups_leave_the_wall_out(root, wall):
    from personal_claude_assistant.backup.files import SKIP_DIRS

    stores, _, _, publish = wall
    _fill(stores)
    publish()
    folder = file_of(root, "alex").parent
    assert folder.name in SKIP_DIRS and [p.name for p in folder.parent.iterdir()] == [folder.name]


# ---- running -------------------------------------------------------------------------------------------


@pytest.fixture
def offline(monkeypatch):
    import uvicorn

    from personal_claude_assistant.core.agent import MasterAgent

    async def no_model(self, *a, **k):
        raise RuntimeError("offline test: no model calls")

    monkeypatch.setattr(MasterAgent, "oneshot", no_model)
    monkeypatch.setattr(uvicorn, "Server", FakeUvicornServer)


class Running:
    """One instance, started like `assistant --instance <name>` (without a port)."""

    def __init__(self, folder, monkeypatch):
        monkeypatch.setenv("JARVIS_HOME", str(folder))
        self.settings = load_settings()
        self.app = build_core(self.settings)
        build_tools(self.app)
        build_agent(self.app)

    async def __aenter__(self):
        self.task = asyncio.create_task(run_app(self.app))
        async with asyncio.timeout(20):
            while self.app.dash_server is None or getattr(self.app, "stop", None) is None:
                assert not self.task.done()
                await asyncio.sleep(0.01)
        self.web = self.app.dash_server.config.app
        self.http = httpx.AsyncClient(transport=httpx.ASGITransport(app=self.web), base_url="http://t")
        return self

    async def __aexit__(self, *exc):
        await self.http.aclose()
        self.app.stop.set()
        assert await asyncio.wait_for(self.task, 10) == 0

    def device(self, role):
        devices = DeviceStore(self.settings.data_dir / "app.db")
        token, _ = devices.redeem(devices.new_code(self.app.app_parts[0].user_id, role=role)[0], role)
        devices.close()
        return {"Authorization": f"Bearer {token}"}


async def test_the_household_starts_with_the_minimal_config_and_knows_nobody(root, monkeypatch, offline):
    assert cli.main(["new", "home", "--household", "--no-service"]) == 0  # the template as it is
    home = root / "instances" / "home"
    run = Running(home, monkeypatch)
    app = run.app
    assert app.router.role == "user" and app.messages is None and app.cal_client is None
    assert app.health is None and app.location is None and app.manager is None and app.routine_service is None
    assert {a.feature.name for a in app.features} <= household.FEATURES
    for key in ("app:kiosk:1", "app:household", "app:household:other"):  # whatever the session is called
        options = app.agent._options(None, "p", None, session_key=key)
        assert set(options.allowed_tools) <= KIOSK_TOOLS and options.tools == []
        assert {"kitchen", "device", "kiosk_todos"} >= set(options.mcp_servers) - {"plugs", "homegroups"}
    async with run:
        kiosk, phone = run.device("kiosk"), run.device("phone")
        guard = household.HouseholdOnly(None)
        for path in sorted(p for p in route_paths(run.web) if p):
            url = path.replace("{", "").replace("}", "")
            for method in ("GET", "POST", "PUT", "PATCH", "DELETE"):
                if guard.allows(method, url):
                    continue
                for auth in (kiosk, phone):
                    r = await run.http.request(method, url, headers=auth, json={})
                    assert r.status_code == 404, (method, url, r.status_code)
        for path in ("/", "/login", "/notes", "/api/v1/today", "/api/v1/calendar", "/api/v1/messages/new",
                     "/api/v1/household/privacy", "/api/v1/app/update", "/admin"):  # fmt: skip
            assert not guard.allows("GET", path)
            assert (await run.http.get(path)).status_code == 404
        # a phone cannot use what a display may
        assert (await run.http.get("/api/v1/kitchen/shopping", headers=phone)).status_code == 403
        assert (await run.http.get("/api/v1/status", headers=kiosk)).json()["kiosk"] is True
        assert (await run.http.get("/api/v1/kitchen/shopping", headers=kiosk)).status_code == 200
        r = (await run.http.get("/api/v1/todos", headers=kiosk)).json()
        assert r["items"] == [] and r["people"] == []
        assert (await run.http.get("/kiosk")).status_code == 200
        assert (await run.http.get("/healthz")).status_code == 200


async def _until(check):
    async with asyncio.timeout(10):
        while not await check():
            await asyncio.sleep(0.02)


async def test_three_instances_from_the_switch_to_the_display(root, home, monkeypatch, offline, caplog):
    from personal_claude_assistant.todos import wall_feature

    monkeypatch.setattr(wall_feature, "PUBLISH_S", 0.05)
    monkeypatch.setattr(wall_feature, "WATCH_S", 0.05)
    base = {"app": {"enabled": True, "user_id": "u"}, "channels": {"discord": {"enabled": False}},
            "connectivity": {"enabled": False}, "doctor": {"enabled": False}, "calendar": {"enabled": False},
            "health": {"enabled": False}, "transit": {"enabled": False}, "plugs": {"enabled": False},
            "smarthome": {"enabled": False}, "credits": {"enabled": False}}  # fmt: skip
    for name in ("alex", "sam"):
        store = TodoStore(root / "instances" / name / "data" / "state.db")
        store.add(f"Chore of {name}", due=f"{datetime.now():%Y-%m-%d}", source="chat")
        store.add("Secret present", due=f"{datetime.now():%Y-%m-%d}", source="app", project="private")
        store.close()
        (root / "instances" / name / "config.yaml").write_text(yaml.safe_dump(base))
    folders = [root / "instances" / n for n in ("alex", "sam", "home")]
    alex, sam, wall = (Running(f, monkeypatch) for f in folders)
    assert "/wall" in {f"/{c}" for c in sam.app.router.commands}
    async with alex, sam, wall:
        kiosk, phone = wall.device("kiosk"), sam.device("phone")
        events: list[str] = []
        channel = wall.app.ctx.channels["app"]
        monkeypatch.setattr(channel, "broadcast_kiosk", lambda type_, data: events.append(type_))

        async def texts():
            r = await wall.http.get("/api/v1/todos", headers=kiosk)
            assert "Secret" not in r.text
            return [i["text"] for i in r.json()["items"]]

        async def both():
            return await texts() == ["Chore of alex", "Chore of sam"]

        async def only_alex():
            return await texts() == ["Chore of alex"]

        await _until(both)
        tools = wall.app.agent._options(None, "p", None, session_key="app:kiosk:1")
        entry = tools.mcp_servers["kiosk_todos"]["instance"].get_request_handler("tools/call")
        said = await entry.handler(None, entry.params_type(name="list_todos", arguments={"status": "all"}))
        assert said.content[0].text == "- Alex: Chore of alex (today)\n- Sam: Chore of sam (today)"
        url = "/api/v1/household/wall"
        assert (await sam.http.get(url, headers=phone)).json() == {"available": True, "show": True}
        page = (await sam.http.get("/api/v1/household/privacy?lang=de", headers=phone)).json()
        area = {a["key"]: a for a in page["areas"]}
        assert "mit deinem Namen" in area["kiosk"]["others"] and area["todos"]["state"] == "partly"
        assert (await sam.http.put(url, headers=phone, json={"show": "no"})).status_code == 400
        events.clear()
        r = await sam.http.put(url, headers=phone, json={"show": False})
        assert r.json() == {"available": True, "show": False} and not file_of(root, "sam").exists()
        assert await only_alex()

        async def told():
            return events == ["todos.changed"]

        await _until(told)
        page = (await sam.http.get("/api/v1/household/privacy?lang=en", headers=phone)).json()
        area = {a["key"]: a for a in page["areas"]}
        assert "you switched that off" in area["kiosk"]["others"] and area["todos"]["state"] == "private"
        reply = await sam.app.router.commands["wall"](None, "on")
        assert "/wall off" in reply  # it says how to switch it off again
        await _until(both)
        assert (await sam.http.put(url, headers=sam.device("kiosk"), json={"show": False})).status_code == 403
    con = sqlite3.connect(home / "data" / "state.db")
    try:  # the household keeps no copy of anybody's to-dos
        assert con.execute("SELECT COUNT(*) FROM todos").fetchone()[0] == 0
    finally:
        con.close()


def test_the_page_says_it_in_both_languages():
    base = {"me": "sam", "is_admin": False, "admin": "Alex", "people": {"alex": "Alex", "sam": "Sam"},
            "on": {"todos", "chat"}, "display": True}  # fmt: skip

    def area(key, lang="en", **kw):
        p = privacy.page(privacy.Facts(**{**base, **kw}), lang)
        return next(a for a in p["areas"] if a["key"] == key)

    assert "belongs to nobody" in area("kiosk")["others"] and "none of your to-dos" in area("kiosk")["others"]
    assert "niemandem gehört" in area("kiosk", "de")["others"]
    assert "with your initial" in area("kiosk", wall="on")["others"]
    assert "go to Claude" in area("kiosk", wall="on")["others"]
    assert "paired with your own" not in area("kiosk", wall="on")["others"]
    assert "paired with your own" in area("kiosk", wall="off", kiosk=True)["others"]
    assert (
        area("todos", wall="on")["state"] == "partly" and "shared file" in area("todos", wall="on")["stored"]
    )
    assert area("todos", "de", wall="off")["state"] == "private"
    assert area("kiosk", display=False)["state"] == "off"


@pytest.fixture
def equipment(monkeypatch):
    """The home every instance here reaches: a Hue bridge with three lamps and one plug, both faked."""
    from test_party import PartyBridge, Tree
    from test_smarthome import CREDS

    from personal_claude_assistant.plugs import feature as plugs_feature
    from personal_claude_assistant.plugs.service import PlugService
    from personal_claude_assistant.smarthome.hue import HueClient
    from personal_claude_assistant.smarthome.service import HomeService
    from personal_claude_assistant.wiring import assemble

    bridge, tree = PartyBridge(), Tree(on=True)

    def hue(settings):
        transport = httpx.MockTransport(bridge.answer)
        client = HueClient(CREDS, "bridge.test", transport=transport, discover=None)
        return HomeService(client, settings.smarthome.aliases)

    monkeypatch.setattr(assemble, "_make_smarthome", hue)
    monkeypatch.setattr(
        plugs_feature, "PlugService", lambda cfg, _: PlugService(cfg, httpx.MockTransport(tree.answer))
    )
    return bridge, tree


async def test_party_at_the_households_kiosk(root, home, monkeypatch, offline, equipment):
    from personal_claude_assistant.party import service as party_service
    from personal_claude_assistant.party.texts import LINES

    bridge, tree = equipment
    monkeypatch.setattr(party_service, "BEAT", 0.02)
    monkeypatch.setattr(party_service, "MIN_GAP", 0.02)
    run = Running(home, monkeypatch)
    asked: list[str] = []

    async def turn(*a, **k):
        asked.append("model")

    monkeypatch.setattr(run.app.router, "_turns", turn)
    async with run:
        kiosk = run.device("kiosk")
        r = await run.http.post(
            "/api/v1/chat", headers=kiosk, json={"text": "Hey Jarvis, party party!", "lang": "de"}
        )
        assert r.status_code == 200

        async def dances():
            return len(tree.switched) > 2 and bridge.at

        await _until(dances)
        msgs = (await run.http.get("/api/v1/messages", headers=kiosk)).json()["messages"]
        assert msgs[-1]["text"] in LINES["de"]["start"] and asked == []
        await run.http.post("/api/v1/chat", headers=kiosk, json={"text": "party stop", "lang": "de"})

        async def over():
            svc = next(a.service for a in run.app.features if a.feature.name == "party")
            return svc._task.done()

        await _until(over)
        assert tree.on is True  # as before


def test_the_language_and_the_place_as_the_person_really_uses_them(root):
    """Chosen in the app, or saved as a place: not in config.yaml, but what the kiosk goes by today."""
    alex = root / "instances" / "alex"
    raw = {**ALEX, "transit": {"enabled": True}, "location": {"enabled": True}}
    (alex / "config.yaml").write_text(yaml.safe_dump(raw))
    (alex / "data" / "app_settings.json").write_text('{"language": "en"}')
    con = sqlite3.connect(alex / "data" / "state.db")
    con.execute("CREATE TABLE location_zones (name TEXT, lat REAL, lon REAL)")
    con.execute("INSERT INTO location_zones VALUES ('gym', 1, 2), ('Home', 51.5, 7.5)")
    con.commit()
    con.close()
    out = household.like(alex, 8790)
    assert out["notifications"] == {"language": "en"}
    assert out["routines"]["weather"] == {"city": "Musterstadt", "lat": 51.5, "lon": 7.5}
    assert "gym" not in json.dumps(out)
    assert household.profile(out, Settings.model_fields)["transit"]["enabled"] is True
    off = household.like(root / "instances" / "sam", 8790)  # nothing there: nothing switched on by itself
    assert household.profile(off, Settings.model_fields)["transit"]["enabled"] is False


async def _say(run, tool, **args):
    """What the kiosk's Jarvis gets when it uses a tool."""
    options = run.app.agent._options(None, "p", None, session_key="app:kiosk:1")
    assert tool in options.allowed_tools, tool
    _, server, name = tool.split("__")
    entry = options.mcp_servers[server]["instance"].get_request_handler("tools/call")
    result = await entry.handler(None, entry.params_type(name=name, arguments=args))
    return result.content[0].text


async def test_the_kiosk_can_do_the_same_as_on_the_persons_instance(root, monkeypatch, offline, equipment):
    """Every spoken thing once on the admin's Jarvis and once on the household's one."""
    from personal_claude_assistant.transit.client import Departure, Place
    from personal_claude_assistant.transit.efa import EfaClient
    from personal_claude_assistant.wiring import features

    bridge, tree = equipment

    async def locations(self, query, results=1):
        return [Place(query, "de:1")]

    async def departures(self, stop, limit=8, *a, **k):
        when = datetime(2026, 1, 1, 18, 4).astimezone()
        return [Departure(when, when, "U79", "Altstadt", delay_min=3)]

    def weather(settings, *a):
        async def fetch():
            return {
                "city": settings.routines.weather.city,
                "min": 1,
                "max": 6,
                "rain_pct": 30,
                "sky": "cloudy",
            }

        return fetch

    monkeypatch.setattr(features, "_weather_fn", weather)
    monkeypatch.setattr(features, "_hourly_fn", lambda *a: None)
    monkeypatch.setattr(features, "_forecast_fn", lambda *a: None)
    monkeypatch.setattr(EfaClient, "locations", locations)
    monkeypatch.setattr(EfaClient, "departures", departures)
    alex = root / "instances" / "alex"
    raw = {**ALEX, "app": {"enabled": True, "user_id": "u"}, "channels": {"discord": {"enabled": False}},
           "kitchen": {"enabled": True}}  # fmt: skip
    raw |= {k: {"enabled": False} for k in ("health", "calendar", "credits", "connectivity", "doctor")}
    raw["smarthome"] = {k: v for k, v in ALEX["smarthome"].items() if k != "auto"}
    raw["plugs"] = {**ALEX["plugs"], "alerts": []}
    (alex / "config.yaml").write_text(yaml.safe_dump(raw))
    assert cli.main(["new", "home", "--household", "--like", "alex", "--no-service"]) == 0
    before, after = Running(alex, monkeypatch), Running(root / "instances" / "home", monkeypatch)

    def tools(run):
        return set(run.app.agent._options(None, "p", None, session_key="app:kiosk:1").allowed_tools)

    ring = {"mcp__kiosk_ring__ring_phone"}  # needs the share `ring` (tests/test_kiosk_ring.py)
    assert tools(before) == tools(after) == KIOSK_TOOLS - ring
    assert before.settings.agent.model == after.settings.agent.model
    assert before.app.agent.resolve_model(None) == after.app.agent.resolve_model(None)

    async def both(tool, same=True, **args):
        out = []
        for run in (before, after):
            bridge.at.clear()
            tree.on = False
            out.append((await _say(run, tool, **args), len(bridge.at), tree.on))
        assert not same or out[0] == out[1], (tool, args)
        return out[1]

    text, switched, _ = await both("mcp__home__light_set", target="TV lights", on=False)
    assert switched == 2 and "TV lights" in text  # one name, two lamps
    assert (await both("mcp__home__light_set", target="TV lights", brightness=30))[1]
    assert (await both("mcp__home__light_set", target="Lamp Two", on=True))[1]
    assert "TV lights" in (await both("mcp__home__home_status"))[0]
    await both("mcp__home__scene_activate", scene="Nowhere")
    assert (await both("mcp__plugs__plug_set", name="Tea", on=True))[2] is True  # by its alias
    assert "Kettle" in (await both("mcp__plugs__plug_status"))[0]
    assert "U79" in (await both("mcp__transit__departures"))[0]
    await both("mcp__device__set_timer", minutes=5)
    await both("mcp__device__set_alarm", time="07:00")

    # a group made by voice works at once, and is still there after a restart
    made = await both("mcp__homegroups__light_group", name="Reading", members=["Lamp One", "Lamp Two"])
    assert "Reading" in made[0]
    assert (await both("mcp__home__light_set", target="Reading", on=True))[1]
    home = root / "instances" / "home"
    monkeypatch.setenv("JARVIS_HOME", str(home))
    assert set(load_settings().smarthome.aliases) == {"TV lights", "Reading"}

    # one shopping list
    await _say(before, "mcp__kitchen__shopping_add", name="Oat milk")
    assert "Oat milk" in await _say(after, "mcp__kitchen__shopping_list")
    await _say(after, "mcp__kitchen__shopping_add", name="Bread")
    assert "Bread" in await _say(before, "mcp__kitchen__shopping_list")

    async with before, after:  # what the page itself shows: the same routes answer
        for path in ("/kiosk/glance", "/kiosk/display", "/kiosk/wifi", "/kiosk/rooms", "/home", "/plugs"):
            got = []
            for run in (before, after):
                got.append(await run.http.get(f"/api/v1{path}", headers=run.device("kiosk")))
            assert got[0].status_code == got[1].status_code == 200, path
            seen = [r.json() for r in got]
            for g in seen:
                g.pop("time", None)
            assert seen[0] == seen[1], path
            if path == "/kiosk/glance":
                assert seen[1]["weather"]["max"] == 6 and seen[1]["departures"]["items"]


async def test_the_nightly_backup_has_its_own_things_and_nobody_elses(root, home, monkeypatch, offline):
    from personal_claude_assistant.instances.update.probe import report

    money = root / "shared" / "expenses"
    money.mkdir(parents=True)
    sqlite3.connect(money / "expenses.db").execute("CREATE TABLE entries (id)").connection.close()
    picture = home / "data" / "kiosk_rooms" / "living" / "day.webp"
    picture.write_bytes(b"picture")
    file_of(root, "alex").parent.mkdir(parents=True, exist_ok=True)
    file_of(root, "alex").write_text('{"due": [{"text": "Water the plants"}]}')
    run = Running(home, monkeypatch)
    assert report(run.settings)["start_check"] is True  # the updater waits for "start check ok" in its log
    svc = next(a.service for a in run.app.features if a.feature.name == "backup")
    assert svc.dest.name == "home" and svc.dest.is_relative_to(root)
    day = svc.backup()
    names = {p.relative_to(day).as_posix() for p in day.rglob("*") if p.is_file()}
    assert {"data/state.db", "data/app.db", "config/config.yaml", "data/kiosk_rooms/living/day.webp"} <= names
    assert not any("expenses" in n or n.startswith("shared") or "todos-" in n for n in names)
    assert svc.restore_test(day)["ok"]
    async with run:
        checks = next(a.feature for a in run.app.features if a.feature.name == "backup")._checks()
        assert set(checks) == {"db", "healthz", "agent"}
        assert await checks["db"]() is None and await checks["agent"]() is None
