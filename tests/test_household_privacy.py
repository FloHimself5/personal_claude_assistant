# ruff: noqa: E501
"""Who sees what: written from the running setup, honest about the person who runs the computer."""

from types import SimpleNamespace

import pytest
from fastapi import APIRouter, FastAPI
from fastapi.testclient import TestClient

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
    "files",
}  # fmt: skip


def facts(**kw) -> Facts:
    return Facts(**{"me": "sam", "is_admin": False, "admin": "Alex", "people": NAMES, "on": set(AREAS), **kw})


def by_key(p: dict) -> dict[str, dict]:
    return {a["key"]: a for a in p["areas"]}


def test_nothing_shared_is_private_but_the_admin_note_is_there():
    p = page(facts())
    assert {a["key"] for a in p["areas"]} == AREAS
    assert {a["state"] for a in p["areas"]} == {"private"}
    assert "Alex sees nothing" in by_key(p)["mail"]["others"]
    assert "Alex runs the computer" in p["notes"][0] and "cannot prevent" in p["notes"][0]
    assert all(a["stored"] for a in p["areas"])
    # the admin reads the same truth from the other side
    mine = page(facts(me="alex", is_admin=True))
    assert "open Sam's too" in mine["notes"][0] and "Sam sees nothing" in by_key(mine)["mail"]["others"]


def test_switches_and_share_points_change_the_page():
    shares = {k: ["alex"] for k in privacy.SHARE_POINTS}
    a = by_key(page(facts(shares=shares, presence="on", lists=(2, 1), workouts=True)))
    assert {k for k, v in a.items() if v["state"] == "shared"} == {"kitchen", "mealplan", "money"}
    assert {k for k, v in a.items() if v["state"] == "private"} == {"chat", "mail"}
    assert "Home, away" in a["location"]["others"] and "car" in a["location"]["others"]
    assert "which appointment" in a["calendar"]["others"] and a["lists"]["others"].startswith("1 shared")
    off = by_key(page(facts(shares={"us": ["alex"]}, presence="off")))
    assert off["location"]["state"] == "private"
    assert "paused" in by_key(page(facts(shares={"us": ["alex"]}, presence="paused")))["location"]["others"]
    # a workout count needs the message share to get anywhere
    assert by_key(page(facts(workouts=True)))["health"]["state"] == "private"


@pytest.mark.parametrize("f", [
    facts(), facts(shares={k: ["alex"] for k in privacy.SHARE_POINTS}, presence="on", workouts=True, vault=True),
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
