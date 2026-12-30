"""Find a phone from the household's display (findphone/kiosk_*.py): phrases, the requests through the share
point ``ring``, limits, and three instances in a temporary root. No phone rings: the app is played here."""

from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

from personal_claude_assistant.app_api.kiosk_routes import HOUSEHOLD_ROUTES
from personal_claude_assistant.connections.commands import CommandQueue
from personal_claude_assistant.findphone import kiosk_feature
from personal_claude_assistant.findphone.kiosk_phrases import wish
from personal_claude_assistant.findphone.kiosk_ring import (
    GOOD_S,
    MAX_PER_HOUR,
    PAUSE_S,
    Answerer,
    Desk,
    answer_file,
    ask_file,
)
from personal_claude_assistant.findphone.kiosk_texts import TEXTS, ago, line
from personal_claude_assistant.findphone.service import REFUSED, FindPhoneService
from personal_claude_assistant.household import privacy
from personal_claude_assistant.instances import cli, registry
from personal_claude_assistant.kiosk.web import ASSETS, WEB
from tests.test_household_instance import Running, _say, _until, home, offline, root  # noqa: F401

PEOPLE = [("alex", "Alex"), ("sam", "Sam")]


# ---- the words -----------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("said", "who", "lang"),
    [
        ("Hey Jarvis, find Alex's phone", "alex", "en"),
        ("ring Sam's phone!", "sam", "en"),
        ("Ring Sams phone please", "sam", "en"),
        ("Can you please ring Alex's phone?", "alex", "en"),
        ("let Alex phone ring loud", "alex", "en"),
        ("make Sam's phone ring", "sam", "en"),
        ("Where's Sam's cell phone?", "sam", "en"),
        ("find the phone of Sam", "sam", "en"),
        ("Wo ist Sams Handy?", "sam", "de"),
        ("Find Sams Handy", "sam", "de"),
        ("wo ist denn das Handy von Alex", "alex", "de"),
        ("Hey Jarvis, lass Alex' Handy laut klingeln", "alex", "de"),
        ("Lass das Handy von Sam klingeln", "sam", "de"),
        ("Finde bitte Sams Handy", "sam", "de"),
        ("Kannst du Alex Handy klingeln lassen?", "alex", "de"),
        ("Ruf mal Sams Handy an", "sam", "de"),
    ],
)
def test_clear_phrases(said, who, lang):
    assert wish(said, PEOPLE) == ("ring", who, lang)


def test_my_phone_is_a_question_and_other_things_go_on():
    for said in ("where is my phone", "Find my phone!", "I can't find my phone", "ring a phone"):
        assert wish(said, PEOPLE) == ("choose", None, "en")
    for said in ("Wo ist mein Handy?", "Ich finde mein Handy nicht", "Finde das Handy"):
        assert wish(said, PEOPLE) == ("choose", None, "de")
    for said in ("find Robin's phone", "find a phone shop near Sam's phone company", "call Sam", "sam",
                 "put a phone on the shopping list", "where is Sam", "stop", "found it", "x" * 90,
                 "find Sam's phone and turn the lights off"):  # fmt: skip
        assert wish(said, PEOPLE) is None, said
    assert wish("Sam", PEOPLE, asked=True) == ("ring", "sam", None)
    assert wish("milk", PEOPLE, asked=True) is None
    twins = [("a", "Kim Example"), ("b", "Kim Sample"), ("c", "Zoë")]
    assert wish("find Kim's phone", twins).what == "choose"  # which Kim?
    assert wish("find Kim Sample's phone", twins).who == "b" and wish("Zoes Handy", twins, asked=True) is None
    assert wish("wo ist Zoes Handy", twins).who == "c"


def test_stop_only_means_the_phone_while_one_is_called():
    for said in ("stop", "Stop it", "stop the phone", "found it", "Stopp!", "hör auf", "Hab's gefunden"):
        assert wish(said, PEOPLE, active=True).what == "stop", said
        assert wish(said, PEOPLE) is None
    assert wish("stop the party", PEOPLE, active=True) is None


def test_every_text_is_there_twice_with_the_same_places():
    for key, (en, de) in TEXTS.items():
        assert en and de and set(re.findall(r"\{\w+\}", en)) == set(re.findall(r"\{\w+\}", de)), key
    assert [ago(s, "en") for s in (5, 600, 7300, 200_000)] == [
        "a moment ago", "10 minutes ago", "2 hours ago", "2 days ago"]  # fmt: skip
    state = {"state": "unreachable", "left": 0, "wait": 0, "seen": 400}
    assert line(state, "Sam", "de", 1000).endswith("Zuletzt gesehen vor 10 Minuten.")


# ---- the page ------------------------------------------------------------------------------------------


def test_the_page_logic_under_node():
    if not (node := shutil.which("node")):
        pytest.skip("node not available")
    js = Path(__file__).parent / "js" / "phones_test.js"
    r = subprocess.run([node, str(js)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert r.returncode == 0, r.stdout + r.stderr


def test_the_page_loads_it_and_has_its_places():
    html, js, app = ((WEB / n).read_text(encoding="utf-8") for n in ("index.html", "phones.js", "app.js"))
    assert ASSETS["phones.js"].startswith("text/javascript") and '"/kiosk/phones.js"' in app
    assert html.index('src="/kiosk/phones.js"') < html.index('src="/kiosk/app.js"')
    used = set(re.findall(r'\$\("([^"]+)"\)', js))
    assert used and used <= set(re.findall(r'id="([^"]+)"', html))
    assert "innerHTML" not in js and 'id="set-phones-row" hidden' in html


# ---- both sides without a server -----------------------------------------------------------------------


class Phone:
    """The app at the other end of the command channel; decides like PhoneRing.kt."""

    def __init__(self, path):
        self.online, self.awake, self.others, self.rings = True, True, True, 0
        self.ringing, self.sent, self.waiting = False, [], []
        self.q = CommandQueue(path)
        self.q.bind(self)

    def has_listeners(self):
        return self.online

    def broadcast(self, type_, data):
        self.sent.append(data)
        if self.awake:
            asyncio.get_running_loop().call_soon(self.run, data)
        else:
            self.waiting.append(data)

    def run(self, data):
        if data["type"] == "phone.ring":
            if data["payload"]["by"] != "self" and not self.others:
                self.q.ack(data["id"], {"ok": False, "error": REFUSED})
                return
            self.ringing = True
            self.rings += 1
        else:
            self.ringing = False
        self.q.ack(data["id"], {"ok": True, "device": "Test phone"})

    def wake(self):
        self.awake = True
        for data in self.waiting:
            self.run(data)
        self.waiting = []


class Rig:
    def __init__(self, base, who="sam"):
        self.t = 1_800_000_000.0
        self.phone = Phone(base / "instances" / who / "data" / "c.db")
        self.svc = FindPhoneService(self.phone.q, ack_seconds=0.05, clock=lambda: self.t)
        self.told = 0
        self.prefs = base / "instances" / who / "data" / "kiosk_ring.json"
        self.root, self.who = base, who
        self.answerer = self.jarvis()
        self.desk = Desk("home", base, clock=lambda: self.t)

    def jarvis(self):
        return Answerer(self.who, self.root, self.svc, self.prefs, seen=lambda: self.t - 3725,
                        tell=self.tell, clock=lambda: self.t)  # fmt: skip

    async def tell(self):
        self.told += 1

    async def go(self, wait=0.0):
        await self.answerer.tick()
        await asyncio.sleep(0.01 + wait)

    @property
    def state(self):
        return self.desk.state(self.who)["state"]


@pytest.fixture
def rig(root, home):  # noqa: F811
    assert cli.main(["share", "ring", "alex", "sam", "home", "--apply"]) == 0
    return Rig(root)


async def test_ring_and_stop_at_the_kiosk(rig):
    rig.desk.ring("sam")
    assert rig.state == "asked"
    await rig.go()
    assert rig.state == "ringing" and rig.phone.ringing and rig.told == 1
    assert rig.phone.sent[0]["payload"] == {"seconds": 60, "by": "kiosk"}  # the phone can tell who asked
    rig.desk.ring("sam")  # again while it rings: the same call
    await rig.go()
    assert rig.phone.rings == 1
    published = json.loads(answer_file("sam", rig.root).read_text())
    assert set(published) == {"id", "state", "at", "until"}  # no device name, nothing else
    rig.desk.stop("sam")
    await rig.go()
    assert rig.state == "stopped" and not rig.phone.ringing
    rig.t += 61
    assert rig.state == ""  # the display forgets it
    rig.t += 120
    await rig.go()
    rig.desk.tidy()
    assert not list((rig.root / "shared" / "ring" / "cache").iterdir())
    if os.name == "posix":
        assert (rig.root / "shared" / "ring").stat().st_mode & 0o777 == 0o700


async def test_its_time_is_up_or_the_owner_stops_it(rig):
    rig.desk.ring("sam")
    await rig.go()
    await rig.svc.stop()  # "/findphone stop", or the app after its own Stop button (POST /devices/ring/stop)
    await rig.go()
    assert rig.state == "stopped"
    rig.t += PAUSE_S + 1
    rig.desk.ring("sam")
    await rig.go()
    assert rig.state == "ringing"
    rig.t += 61
    assert rig.state == "stopped"


async def test_an_old_request_never_rings(rig):
    rig.desk.ring("sam")
    rig.t += GOOD_S + 1  # Sam's Jarvis was down
    assert rig.state == "unreachable"
    await rig.go()
    assert not rig.phone.sent and rig.answerer.answer == {}
    rig.t -= 3600  # a clock that jumps back does not make it new either
    await rig.go()
    assert not rig.phone.sent


async def test_a_phone_that_wakes_up_later_is_silenced_at_once(rig):
    rig.phone.awake = False  # its connection looks open, but it sleeps
    rig.desk.ring("sam")
    await rig.go(0.1)
    state = rig.desk.state("sam")
    assert state["state"] == "unreachable" and rig.told == 0
    assert state["seen"] == (rig.t - 3725) // 60 * 60  # to the minute
    rig.t += 4 * 3600
    rig.phone.wake()
    await asyncio.sleep(0.01)
    assert rig.phone.rings == 1 and not rig.phone.ringing
    assert rig.phone.sent[-1]["type"] == "phone.ring_stop"


async def test_offline(rig):
    rig.phone.online = False
    rig.desk.ring("sam")
    await rig.go()
    assert rig.state == "unreachable"
    rig.phone.online = True
    rig.t += 5
    await rig.go()
    assert not rig.phone.sent


async def test_stop_while_it_is_still_called(rig):
    rig.phone.awake = False
    rig.svc.ack_seconds = 0.3
    rig.desk.ring("sam")
    await rig.go()
    rig.desk.stop("sam")
    ticking = asyncio.create_task(rig.go())
    await asyncio.sleep(0.05)
    assert rig.state == "stopped"
    rig.phone.wake()
    await ticking
    await asyncio.sleep(0.05)
    assert not rig.phone.ringing and rig.state == "stopped" and rig.told == 0


async def test_pause_and_limit(rig):
    async def once():
        rig.desk.ring("sam")
        await rig.go()
        out = rig.desk.state("sam")
        rig.desk.stop("sam")
        await rig.go()
        return out

    assert (await once())["state"] == "ringing"
    rig.t += 5
    state = await once()
    assert state["state"] == "pause" and 0 < state["wait"] <= PAUSE_S
    for _ in range(MAX_PER_HOUR - 1):
        rig.t += PAUSE_S + 1
        assert (await once())["state"] == "ringing"
    rig.t += PAUSE_S + 1
    rig.answerer = rig.jarvis()  # a restart does not reset it
    state = await once()
    assert state["state"] == "limit" and 3000 < state["wait"] <= 3600
    assert rig.phone.rings == MAX_PER_HOUR
    rig.t += 3600
    assert (await once())["state"] == "ringing"


async def test_the_persons_own_switches(rig):
    await rig.answerer.set_allow(False)
    rig.desk.ring("sam")
    await rig.go()
    assert rig.state == "off" and not rig.phone.sent
    await rig.answerer.set_allow(True)
    rig.phone.others = False  # "Let others ring my phone" in the app
    rig.desk.ring("sam")
    await rig.go()
    assert rig.state == "off" and rig.phone.rings == 0
    rig.phone.others = True
    rig.t += 11
    rig.desk.ring("sam")
    await rig.go()
    assert rig.phone.ringing
    await rig.answerer.set_allow(False)  # in the middle of it
    assert not rig.phone.ringing and rig.state == "stopped"
    rig.prefs.write_text("{broken")
    assert not rig.answerer.allow  # when in doubt: no


async def test_a_restart_of_the_persons_jarvis_does_not_ring_twice(rig):
    rig.desk.ring("sam")
    await rig.go()
    rig.answerer = rig.jarvis()
    await rig.go()
    assert rig.phone.rings == 1 and rig.state == "ringing"
    rig.desk.stop("sam")
    await rig.go()
    assert rig.state == "stopped" and not rig.phone.ringing


async def test_only_members_and_only_the_household(rig):
    shared = registry.load_shared(rig.root)
    with pytest.raises(KeyError):
        rig.desk.ring("robin")
    assert Desk("alex", rig.root).people() == []  # a person's instance cannot ask
    ask = {"id": "x1", "at": rig.t, "op": "ring"}
    rig.desk.ring("sam")
    ask_file("home", "sam", rig.root).unlink()
    ask_file("alex", "sam", rig.root).write_text(json.dumps(ask))  # signed by a person: not looked at
    await rig.go()
    assert not rig.phone.sent
    registry.save(registry.load(rig.root), rig.root, shared={**shared, "ring": ["alex", "home"]})
    ask_file("home", "sam", rig.root).write_text(json.dumps(ask))
    await rig.go()
    assert not rig.phone.sent and not rig.answerer.available
    assert [w for w, _ in rig.desk.people()] == ["alex"]


async def test_odd_files(rig):
    folder = ask_file("home", "sam", rig.root)
    folder.parent.mkdir(parents=True, exist_ok=True)
    for text in ("", "[]", '{"id": 5}', '{"id": "a", "at": "now", "op": "ring"}', '{"id": "a", "at": NaN}',
                 '{"id": "a", "at": 1e999, "op": "ring"}', "x" * 9000):  # fmt: skip
        folder.write_text(text)
        await rig.go()
    assert not rig.phone.sent
    rig.desk.ring("sam")
    call = rig.desk.calls["sam"].id
    for more in ({"state": "at the cinema"}, {"state": "ringing", "until": "x"}, {"state": None}):
        answer_file("sam", rig.root).write_text(json.dumps({"id": call, "at": rig.t, **more}))
        assert rig.state in ("asked", "stopped")


def test_the_share_needs_the_household(root, capsys):  # noqa: F811
    assert cli.main(["share", "ring", "alex", "sam", "--apply"]) == 2
    assert "ring needs the household" in capsys.readouterr().out


def test_the_page_who_sees_what():
    base = {"me": "sam", "people": {"alex": "Alex", "sam": "Sam"}, "display": True, "on": {"chat"}}

    def shown(lang, **kw):
        page = privacy.page(privacy.Facts(**{**base, **kw}), lang)
        return next(a for a in page["areas"] if a["key"] == "kiosk")["others"]

    assert "make your phone ring" in shown("en", ring="on") and "last seen" in shown("en", ring="on")
    assert "Handy klingeln" in shown("de", ring="on") and "zuletzt gesehen" in shown("de", ring="on")
    assert "switched that off" in shown("en", ring="off") and "ausgeschaltet" in shown("de", ring="off")
    assert "ring" not in shown("en").split("chats.")[1]


# ---- three instances -----------------------------------------------------------------------------------


async def test_from_the_kiosk_to_the_phone_and_back(root, home, monkeypatch, offline):  # noqa: F811
    assert cli.main(["share", "ring", "alex", "sam", "home", "--apply"]) == 0
    monkeypatch.setattr(kiosk_feature, "POLL_S", 0.03)
    monkeypatch.setattr(kiosk_feature, "WATCH_S", 0.03)
    base = {"app": {"enabled": True, "user_id": "u"}, "channels": {"discord": {"enabled": False}},
            "connectivity": {"enabled": False}, "doctor": {"enabled": False}, "calendar": {"enabled": False},
            "health": {"enabled": False}, "transit": {"enabled": False}, "plugs": {"enabled": False},
            "smarthome": {"enabled": False}, "credits": {"enabled": False},
            "findphone": {"ack_seconds": 1}, "notifications": {"language": "en"}}  # fmt: skip
    for name in ("alex", "sam"):
        (root / "instances" / name / "config.yaml").write_text(yaml.safe_dump(base))
    alex, sam, wall = (Running(root / "instances" / n, monkeypatch) for n in ("alex", "sam", "home"))
    url, mine = "/api/v1/kiosk/phones", "/api/v1/household/ring"
    async with alex, sam, wall:
        kiosk, phone = wall.device("kiosk"), sam.device("phone")
        app, screen = sam.app.ctx.channels["app"], wall.app.ctx.channels["app"]
        got: list[dict] = []
        events: list[tuple] = []
        monkeypatch.setattr(screen, "send_kiosk", lambda c, t, d: events.append((t, d)))
        monkeypatch.setattr(screen, "broadcast_kiosk", lambda t, d: events.append((t, d)))

        async def play_the_app():
            q = app.subscribe(app.chat_id)
            while True:
                e = await q.get()
                got.append(e)
                if e["type"] == "command":
                    r = await sam.http.post(f"/api/v1/commands/{e['data']['id']}/ack", headers=phone,
                                            json={"ok": True, "device": "Secret device"})  # fmt: skip
                    assert r.status_code == 200

        async def view():
            r = await wall.http.get(url, headers=kiosk)
            assert "Secret" not in r.text
            return {p["id"]: p for p in r.json()["people"]}

        async def say(words):
            before = len(replies)
            r = await wall.http.post("/api/v1/chat", headers=kiosk, json={"text": words, "lang": "en"})
            assert r.status_code == 200

            async def answered():
                return len(replies) > before

            await _until(answered)
            return replies[-1]

        replies: list[str] = []
        send = screen.send

        async def keep(msg):
            replies.append(msg.text)
            return await send(msg)

        monkeypatch.setattr(screen, "send", keep)
        assert [(p["name"], p["badge"], p["state"]) for p in (await view()).values()] == [
            ("Alex", "A", ""), ("Sam", "S", "")]  # fmt: skip

        # nobody at the other end
        assert "Sam's phone is not reachable" in await say("find Sam's phone")
        assert "Zuletzt" not in replies[-1] and (await view())["sam"]["state"] == "unreachable"
        assert ("ring.show", {"who": "sam"}) in events
        await sam.http.get(mine, headers=phone)  # the phone talks to its Jarvis: seen now

        # by voice, no model involved (`offline` would fail)
        task = asyncio.create_task(play_the_app())
        service = next(a.service for a in sam.app.features if a.feature.name == "findphone")
        service._last = None  # not wait 10 s here
        assert "Handy von Sam klingelt" in await say("Hey Jarvis, wo ist Sams Handy?")
        commands = [e["data"] for e in got if e["type"] == "command"]
        assert [c["type"] for c in commands] == ["phone.ring"] and commands[0]["payload"]["by"] == "kiosk"

        async def told():
            return any("Asked for at the kiosk" in json.dumps(e["data"]) for e in got)

        await _until(told)
        assert 50 < (await view())["sam"]["left"] <= 60
        assert "quiet again" in await say("stop")
        assert got[-1]["data"]["type"] == "phone.ring_stop" and (await view())["sam"]["state"] == "stopped"
        assert ("ring.changed", {}) in events

        # "my phone" is a question, the page shows the names
        events.clear()
        assert await say("where is my phone") == "Whose phone? Alex or Sam?"
        assert ("ring.show", {}) in events
        assert "Alex's phone is not reachable" in await say("Alex")

        # through the model's tool, and only for the kiosk of the household
        assert "rang a moment ago" in await _say(wall, "mcp__kiosk_ring__ring_phone", person="Sam")
        assert "No phone is ringing" in await _say(wall, "mcp__kiosk_ring__ring_phone", stop=True)
        for run in (alex, sam):
            options = run.app.agent._options(None, "p", None, session_key="app:kiosk:1")
            assert "kiosk_ring" not in options.mcp_servers
            assert (await run.http.get(url, headers=run.device("kiosk"))).status_code == 404

        # by touch
        assert {(m, u.removeprefix("/api/v1")) for m, u in [("GET", url), ("POST", url)]} == HOUSEHOLD_ROUTES
        for bad in ({}, {"who": "sam"}, {"who": "sam", "action": "locate"}, {"who": 3, "action": "ring"}):
            assert (await wall.http.post(url, headers=kiosk, json=bad)).status_code == 400
        for who in ("home", "robin", "../sam"):
            r = await wall.http.post(url, headers=kiosk, json={"who": who, "action": "ring"})
            assert r.status_code == 404
        assert (await wall.http.get(url)).status_code == 401
        assert (await wall.http.get(url, headers=wall.device("phone"))).status_code == 403

        # Sam's own switch
        assert (await sam.http.get(mine, headers=phone)).json() == {"available": True, "allow": True}
        assert (await sam.http.put(mine, headers=phone, json={"allow": "no"})).status_code == 400
        assert (
            await sam.http.put(mine, headers=sam.device("kiosk"), json={"allow": False})
        ).status_code == 403
        r = await sam.http.put(mine, headers=phone, json={"allow": False})
        assert r.json() == {"available": True, "allow": False}
        r = await wall.http.post(url, headers=kiosk, json={"who": "sam", "action": "ring"})
        assert r.json()["people"][1]["state"] == "asked"

        async def refused():
            return (await view())["sam"]["state"] == "off"

        await _until(refused)
        page = (await sam.http.get("/api/v1/household/privacy?lang=en", headers=phone)).json()
        area = next(a for a in page["areas"] if a["key"] == "kiosk")
        assert "cannot make your phone ring" in area["others"]
        assert "Let others ring my phone" in await sam.app.router.commands["kioskring"](None, "on")
        assert "kioskring" not in wall.app.router.commands
        task.cancel()
