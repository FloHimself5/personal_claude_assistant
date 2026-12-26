# ruff: noqa: E501
"""Who sees what: written from the running setup, honest about the person who runs the computer."""

from types import SimpleNamespace

import pytest
from fastapi import APIRouter, FastAPI
from fastapi.testclient import TestClient

from personal_claude_assistant.app_api.devices import DeviceStore
from personal_claude_assistant.core.feature import ApiDeps, FeatureContext
from personal_claude_assistant.household import privacy
from personal_claude_assistant.household.feature import HouseholdFeature
from personal_claude_assistant.household.privacy import Facts, page, rows
from personal_claude_assistant.instances import registry
from personal_claude_assistant.instances.registry import Instance
from personal_claude_assistant.lists.service import ListsService
from personal_claude_assistant.lists.store import ListStore

NAMES = {"alex": "Alex", "sam": "Sam"}
AREAS = {
    "chat", "mail", "calendar", "location", "kitchen", "mealplan", "money", "lists", "messages", "us", "health",
    "files", "todos", "notes", "ideas", "jokes", "home", "kiosk",
}  # fmt: skip


def facts(**kw) -> Facts:
    return Facts(**{"me": "sam", "is_admin": False, "admin": "Alex", "people": NAMES, "on": set(AREAS), **kw})


def by_key(p: dict) -> dict[str, dict]:
    return {a["key"]: a for a in p["areas"]}


def test_nothing_shared_is_private_but_the_admin_note_is_there():
    p = page(facts())
    assert {a["key"] for a in p["areas"]} == AREAS
    a = by_key(p)
    assert {k for k, v in a.items() if v["state"] == "private"} == AREAS - {"home", "kiosk"}
    assert a["home"]["state"] == "partly" and "come or leave" in a["home"]["others"]  # both live there
    assert a["kiosk"]["state"] == "off"
    assert "Alex sees nothing" in by_key(p)["mail"]["others"]
    assert "Alex runs the computer" in p["notes"][0] and "cannot prevent" in p["notes"][0]
    assert all(a["stored"] for a in p["areas"])
    # the admin reads the same truth from the other side
    mine = page(facts(me="alex", is_admin=True))
    assert "open Sam's too" in mine["notes"][0] and "Sam sees nothing" in by_key(mine)["mail"]["others"]


def test_switches_and_share_points_change_the_page():
    shares = {k: ["alex"] for k in privacy.SHARE_POINTS}
    a = by_key(page(facts(shares=shares, presence="on", lists=(2, 1), workouts=True)))
    assert {k for k, v in a.items() if v["state"] == "shared"} == {
        "kitchen", "mealplan", "money", "ideas", "jokes", "home",
    }  # fmt: skip
    assert {k for k, v in a.items() if v["state"] == "private"} == {"chat", "mail", "todos", "notes"}
    assert "Home, away" in a["location"]["others"] and "car" in a["location"]["others"]
    assert "which appointment" in a["calendar"]["others"] and a["lists"]["others"].startswith("1 shared")
    off = by_key(page(facts(shares={"us": ["alex"]}, presence="off")))
    assert off["location"]["state"] == "private"
    assert "paused" in by_key(page(facts(shares={"us": ["alex"]}, presence="paused")))["location"]["others"]
    # lists are shared through the folder of "Us", also when the page "Us" itself is off
    assert by_key(page(facts(lists=(2, 1))))["lists"]["state"] == "partly"
    # a workout count needs the message share to get anywhere
    assert by_key(page(facts(workouts=True)))["health"]["state"] == "private"


def test_the_less_flattering_facts_are_said():
    shares = {k: ["alex"] for k in privacy.SHARE_POINTS}
    f = facts(shares=shares, kiosk=True, care=True, presence="on")
    p, a = page(f), by_key(page(f))
    assert "medicine" in a["health"]["others"] and a["health"]["state"] == "partly"
    assert "only for yourself" in a["money"]["others"] and "receipts" in a["money"]["others"]
    kiosk = a["kiosk"]["others"]
    assert "visitors" in kiosk and "all your open to-dos" in kiosk and "quiet line" in kiosk
    assert a["todos"]["state"] == "partly" and "anybody in the room" in a["todos"]["others"]
    notes = " ".join(p["notes"])
    assert "not encrypt" in notes and "reply you changed" in notes  # copies and sealed drafts on the phone
    assert "sent later" in notes and "when somebody came home" in notes and "shared areas" in notes
    # a dinner somebody else cooks is sent to them although the plan itself is not shared
    assert "as the cook" in by_key(page(facts(shares={"messages": ["alex"]})))["mealplan"]["others"]


def test_what_was_entered_before_a_function_was_switched_off_is_not_called_gone():
    f = facts(on=AREAS - {"money", "ideas"}, dormant={"expenses", "ideas"})
    a = by_key(page(f))
    for k in ("money", "ideas"):
        assert a[k]["state"] == "partly" and "entered there before" in a[k]["others"]
    assert by_key(page(facts(on=set())))["money"]["state"] == "off"


def test_a_paired_display_is_found(tmp_path):
    settings = SimpleNamespace(data_dir=tmp_path)
    assert not privacy.has_kiosk(settings)
    st = DeviceStore(tmp_path / "app.db")
    st.redeem(st.new_code("o")[0], "phone")
    assert not privacy.has_kiosk(settings)
    st.redeem(st.new_code("o", role="kiosk")[0], "wall")
    assert privacy.has_kiosk(settings)
    st.revoke("wall")
    assert not privacy.has_kiosk(settings)
    st.close()
    (tmp_path / "app.db").write_bytes(b"x" * 500)
    assert privacy.has_kiosk(settings)  # not readable: say more is seen, not less


@pytest.mark.parametrize("f", [
    facts(), facts(shares={k: ["alex"] for k in privacy.SHARE_POINTS}, kiosk=True, care=True, lists=(1, 1)),
    facts(dormant={"kitchen", "us"}, on={"kitchen"}), facts(shares={k: ["alex"] for k in privacy.SHARE_POINTS}, presence="on", workouts=True, vault=True),
    facts(on=set()), Facts(),
])  # fmt: skip
def test_german_and_english_are_complete(f):
    en, de = page(f, "en"), page(f, "de")
    assert [a["state"] for a in en["areas"]] == [a["state"] for a in de["areas"]]
    for p in (en, de):
        for t in [*p["notes"], *(a[k] for a in p["areas"] for k in ("title", "others", "stored"))]:
            assert t.strip() and "{" not in t
    for r in rows(f):
        for pair in (r.others, r.stored):
            assert pair[0] != pair[1]
    assert en["notes"] != de["notes"]


@pytest.fixture
def client(tmp_path, monkeypatch):
    root = tmp_path / "root"
    monkeypatch.setenv("JARVIS_ROOT", str(root))
    registry.save(
        [Instance("alex", 8787, person="Alex"), Instance("sam", 8788, person="Sam")], root,
        shared={"us": ["alex", "sam"], "kitchen": ["alex"], "mealplan": ["alex", "sam"]}, admin="alex",
    )  # fmt: skip
    lists = ListsService(
        ListStore(tmp_path / "l.db", "sam"), ListStore(tmp_path / "s.db", "sam"), "sam", NAMES
    )
    presence = SimpleNamespace(share=False)
    presence.api = lambda: {"share": presence.share, "me": {"paused": False}}
    settings = SimpleNamespace(
        base_dir=root / "instances" / "sam",
        instance=SimpleNamespace(managed=True, role="user", admin_name="Alex"),
        kitchen=SimpleNamespace(db=tmp_path / "k.db"),
        location=SimpleNamespace(history_days=3),
    )
    us = SimpleNamespace(presence=presence, store=SimpleNamespace(path=tmp_path / "us.db"))
    plan = SimpleNamespace(store=SimpleNamespace(shared=False, path=tmp_path / "m.db"))
    services = {"us": us, "lists": lists, "location": object(), "kitchen": object(), "mealplan": plan}
    f = HouseholdFeature()
    f.build(FeatureContext(settings, {}, tmp_path, services=services), {})
    router = APIRouter()
    f.api_routes(router, ApiDeps(auth=lambda: None))
    app = FastAPI()
    app.include_router(router)
    return TestClient(app), presence, lists


def test_the_route_follows_the_real_settings(client):
    c, presence, lists = client
    p = c.get("/household/privacy").json()
    a = by_key(p)
    assert (p["partner"], p["admin"], p["you_are_admin"]) == ("Alex", "Alex", False)
    assert a["kitchen"]["state"] == "private"  # Sam is not a member of that share
    assert a["mealplan"]["state"] == "private"  # in the registry, but this instance runs on its own plan
    assert a["location"]["state"] == "private" and "3 days" in a["location"]["stored"]
    assert a["mail"]["state"] == "off"
    presence.share = True
    lists.shared.create("Trip")
    a = by_key(c.get("/household/privacy?lang=de").json())
    assert a["location"]["state"] == "partly" and "Zu Hause" in a["location"]["others"]
    assert a["lists"]["state"] == "partly" and "Trip" not in str(a)
