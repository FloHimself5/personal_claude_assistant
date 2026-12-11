"""Lidl review mapping: suggestions, map/new/ignore, remembered names, the app endpoint, normalize misses.
Fakes only (a tmp kitchen.db and lidl.db), no network."""

import httpx
import pytest
from fastapi import APIRouter, FastAPI

from personal_claude_assistant.config import LidlConfig
from personal_claude_assistant.core.feature import ApiDeps
from personal_claude_assistant.kitchen.service import KitchenService
from personal_claude_assistant.kitchen.store import KitchenStore
from personal_claude_assistant.lidl.commands import lidl_command
from personal_claude_assistant.lidl.feature import LidlFeature
from personal_claude_assistant.lidl.match import decide, suggest
from personal_claude_assistant.lidl.normalize import normalize
from personal_claude_assistant.lidl.parse import Item
from personal_claude_assistant.lidl.store import LidlStore
from personal_claude_assistant.lidl.sync import LidlSync


@pytest.fixture
def rig(tmp_path):
    kstore = KitchenStore(tmp_path / "kitchen.db")
    kstore.ensure_product("Vollmilch")
    kstore.ensure_product("Käse")
    kitchen = KitchenService(kstore)

    async def noop(*a, **k):
        return None

    sync = LidlSync(
        LidlConfig(enabled=True),
        LidlStore(tmp_path / "lidl.db"),
        lambda: None,
        kitchen=kitchen,
        expenses=None,
        say_admin=noop,
        post_card=noop,
    )
    return sync, kstore


def test_suggest_finds_similar_products(rig):
    _, kstore = rig
    assert suggest("Vollmilch Xyz 3,8%", kstore.products())[:1] == ["Vollmilch"]
    assert suggest("Kaese Scheiben", kstore.products())[:1] == ["Käse"]
    assert suggest("Zzzz", kstore.products()) == []


def test_normalize_umlaut_spelling_and_abbrevs():
    assert normalize("Kaese Scheiben").category == "dairy"
    assert normalize("Vollm. 3,5%").name == "Vollmilch"
    assert normalize("Gurk. Bio").name == "Gurke"


async def test_review_groups_and_map_to_existing(rig):
    sync, kstore = rig
    for _ in range(2):
        sync.store.review_add("T1", Item("Plonk Vollm", 1, None))
    sync.store.review_add("T1", Item("Qwerty", 1, None))
    items = sync.review_items()
    assert [i["name"] for i in items] == ["Plonk Vollm", "Qwerty"] and items[0]["count"] == 2
    assert "Vollmilch" in items[0]["suggestions"]
    assert await sync.map_item("Plonk Vollm", "Vollmilch") == 2
    assert kstore.stock_of(kstore.find_product("Vollmilch").id)[0].qty == 2
    assert [i["name"] for i in sync.review_items()] == ["Qwerty"]
    # remembered: the next receipt is matched without review
    d = decide("plonk  vollm", sync.store, kstore, sync.cfg)
    assert (d.kind, d.name) == ("product", "Vollmilch")


async def test_map_new_creates_product_and_ignore_is_remembered(rig):
    sync, kstore = rig
    sync.store.review_add("T1", Item("Qwerty Käse", 1, None))
    sync.store.review_add("T1", Item("Gizmo", 1, None))
    await sync.map_item("Qwerty Käse", "Alex Spezialkäse", new=True)
    p = kstore.find_product("Alex Spezialkäse")
    assert p is not None and p.category == "dairy"
    await sync.map_item("Gizmo", "")
    assert sync.store.review() == []
    assert decide("Gizmo", sync.store, kstore, sync.cfg).kind == "ignore"


async def test_review_endpoint(rig, tmp_path):
    sync, kstore = rig
    feature = LidlFeature()
    feature.sync = sync

    class D:
        name = "Phone"

    app = FastAPI()
    router = APIRouter(prefix="/api/v1")
    feature.api_routes(router, ApiDeps(auth=lambda: D()))
    app.include_router(router)
    http = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")
    sync.store.review_add("T1", Item("Plonk Vollm", 3, None))
    sync.store.review_add("T1", Item("Plonk Vollm", 1, None))
    sync.store.review_add("T1", Item("Gizmo", 1, None))
    r = (await http.get("/api/v1/lidl/review")).json()["items"]
    assert r[0]["name"] == "Plonk Vollm" and "Vollmilch" in r[0]["suggestions"]
    bad = await http.post("/api/v1/lidl/review", json={"name": "Gizmo", "action": "map"})
    assert bad.status_code == 400
    ok = await http.post(
        "/api/v1/lidl/review", json={"name": "Plonk Vollm", "action": "map", "product": "Vollmilch"}
    )
    assert ok.json() == {"resolved": 2, "remaining": 1}
    ign = await http.post("/api/v1/lidl/review", json={"name": "Gizmo", "action": "ignore"})
    assert ign.json() == {"resolved": 1, "remaining": 0}


async def test_command_review_shows_suggestions_and_map_new(rig, tmp_path):
    sync, kstore = rig
    feature = LidlFeature()
    feature.sync, feature.data_dir = sync, tmp_path
    sync.store.review_add("T1", Item("Plonk Vollm", 1, None))
    handler = lidl_command(feature)
    out = await handler(None, "review")  # type: ignore[arg-type]
    assert "Plonk Vollm" in out and "Vollmilch" in out
    await handler(None, "map Plonk Vollm = Sams Haferdrink")  # type: ignore[arg-type]
    assert kstore.find_product("Sams Haferdrink") is not None
