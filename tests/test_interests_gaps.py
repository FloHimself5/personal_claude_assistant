"""Interests wave 3 gaps: shared scope, declined proposals, catalog matching, small-talk setting, app API."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI
from test_us import Pair

from personal_claude_assistant.app_api.api import app_api_router
from personal_claude_assistant.app_api.devices import DeviceStore
from personal_claude_assistant.channels.app_ch import AppChannel
from personal_claude_assistant.channels.app_log import AppLog
from personal_claude_assistant.config import InterestsConfig
from personal_claude_assistant.core.actions import ActionRegistry, durable_ids, registry, set_registry
from personal_claude_assistant.core.interfaces import IncomingMessage
from personal_claude_assistant.instances import overrides
from personal_claude_assistant.interests.feature import InterestsFeature
from personal_claude_assistant.interests.learn import Catalog, CatalogMatch, Learner, from_artists, from_facts
from personal_claude_assistant.interests.service import InterestsService
from personal_claude_assistant.interests.store import InterestsStore
from personal_claude_assistant.usersettings import catalog

NOW = datetime(2026, 12, 10, 8, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def fresh_registry():
    set_registry(ActionRegistry())
    yield
    set_registry(None)


@pytest.fixture
def pair(tmp_path):
    p = Pair(tmp_path)
    for who in ("alice", "bob"):
        p.svc[who].interests = InterestsService(InterestsStore(":memory:"), clock=lambda: NOW)
    return p


async def press(pair, who, label):
    await pair.posts[who][-1][1][label]()


# -- 1: scope flag -----------------------------------------------------------------------------------
async def test_shared_interest_gets_scope_us_and_reverts(pair):
    ia, ib = pair.a.interests, pair.b.interests
    ia.add("Example FC", "team")
    ib.add("Example FC", "team")
    ib.add("Private Band", "artist")
    pair.a.propose_interest("Example FC", "team")
    assert ia.store.find("Example FC").scope == "me"  # one yes is not shared
    await pair.b.ask_interest_proposals()
    await press(pair, "bob", "Yes")
    assert ib.store.find("Example FC").scope == "us"
    await pair.a.ask_interest_proposals()  # the proposer's side catches up on its next poll
    assert ia.store.find("Example FC").scope == "us"
    assert ib.store.find("Private Band").scope == "me"
    pair.b.unshare_interest("example")
    assert ib.store.find("Example FC").scope == "me"
    await pair.a.ask_interest_proposals()
    assert ia.store.find("Example FC").scope == "me"


def test_set_shared_by_name():
    svc = InterestsService(InterestsStore(":memory:"), clock=lambda: NOW)
    svc.add("Sample Show", "show")
    assert svc.set_shared("sample", True).scope == "us"
    assert svc.set_shared("sample", False).scope == "me"
    assert svc.set_shared("nothing", True) is None


# -- 2: declined proposals ---------------------------------------------------------------------------
async def test_decline_notice_reaches_proposer_and_is_cleaned_up(pair):
    pair.a.propose_interest("Example FC", "team")
    await pair.b.ask_interest_proposals()
    await press(pair, "bob", "No")
    assert [r["name"] for r in pair.a.sint.declined()] == ["Example FC"]
    assert pair.a.sint.waiting() == []
    assert "declined" in pair.a.sint.text()
    rows = pair.b.store._select("sdeclines")  # only the key crosses, no reason
    assert set(rows[0]) == {"owner", "visible_to", "key", "created"}
    assert pair.a.shared_overview()["declined"][0]["name"] == "Example FC"
    assert pair.a.sint.dismiss("Example FC") is True
    assert pair.a.sint.declined() == []


async def test_unshare_is_not_a_decline(pair):
    pair.a.propose_interest("Example FC", "team")
    await pair.b.ask_interest_proposals()
    await press(pair, "bob", "Yes")
    pair.b.unshare_interest("example")
    assert pair.a.sint.declined() == []
    assert [r["name"] for r in pair.a.sint.waiting()] == ["Example FC"]


async def test_unanswered_and_declined_proposals_expire(pair):
    pair.a.propose_interest("Old One", "hobby")
    pair.a.propose_interest("Declined One", "hobby")
    pair.b.sint.decline("Declined One", pair.clock())
    assert pair.a.sint.expire(pair.clock()) == 0
    pair.clock.now = pair.clock() + timedelta(days=31)
    await pair.a.ask_interest_proposals()
    assert pair.a.sint.waiting() == [] and pair.a.sint.declined() == []


async def test_partner_non_shared_interests_never_cross(pair):
    pair.b.interests.add("Private Band", "artist")
    pair.a.propose_interest("Example FC", "team")
    await pair.b.ask_interest_proposals()
    assert pair.a.shared_overview() == {
        "shared": [],
        "waiting": [{"key": "example fc", "name": "Example FC", "kind": "team"}],
        "declined": [],
    }
    assert "Private Band" not in str(pair.a.store._db.execute("SELECT * FROM sinterests").fetchall())


# -- 3: catalog matching -----------------------------------------------------------------------------
class Sent:
    def __init__(self):
        self.sent = []

    async def send(self, text, actions=None, **kw):
        self.sent.append((text, actions))
        return ["1"]


def make_learn(signals, cat):
    store = InterestsStore(":memory:")

    async def prov():
        return signals

    svc = InterestsService(store, clock=lambda: NOW)
    svc.learner = Learner(store, [prov], 5)
    svc.catalog = cat
    svc.notify = Sent()
    return svc


def yes_payloads(svc):
    out = {}
    for _t, actions in svc.notify.sent:
        p = registry().get(durable_ids(actions)["Yes"])["payload"]
        out[p["name"]] = p
    return out


async def test_catalog_sets_kind_and_source_id_and_budget():
    calls = []

    async def show(name):
        calls.append("show")
        return CatalogMatch("show", {"tvmaze": {"id": 5}}) if name == "Sample Show" else None

    async def team(name):
        calls.append("team")
        return CatalogMatch("team", {"openligadb": {"team_id": 7, "leagues": ["bl1"]}})

    async def stock(name):
        return CatalogMatch("stock", {"markets": {"symbol": "BTC-USD"}})

    sig = from_facts(
        ["Sam likes Sample Show", "Sam likes Example FC", "Sam likes Bitcoin", "Sam likes Unknown Thing"]
    )
    svc = make_learn(sig, Catalog(team=team, show=show, stock=stock, max_lookups=2))
    assert await svc.suggest(NOW.timestamp()) == 4
    got = yes_payloads(svc)
    assert got["Sample Show"]["kind"] == "show" and got["Sample Show"]["source_ids"]["tvmaze"]["id"] == 5
    assert (
        got["Example FC"]["kind"] == "team" and got["Example FC"]["source_ids"]["openligadb"]["team_id"] == 7
    )
    assert got["Bitcoin"]["kind"] == "stock"  # the local stock check does not use the lookup budget
    assert "source_ids" not in got["Unknown Thing"]  # budget used up: local guess stays
    assert len(calls) == 2


async def test_catalog_failure_keeps_local_guess_and_yes_stores_source_ids():
    async def boom(name):
        raise RuntimeError("down")

    svc = make_learn(from_facts(["Sam likes Sample Show"]), Catalog(show=boom))
    assert await svc.suggest(NOW.timestamp()) == 1
    assert "source_ids" not in yes_payloads(svc)["Sample Show"]
    await svc._learn_yes(
        {"name": "Sample Show", "kind": "show", "strength": 2, "source_ids": {"tvmaze": {"id": 5}}}
    )
    assert svc.store.find("Sample Show").source_ids == {"tvmaze": {"id": 5}}


async def test_catalog_skips_candidates_with_a_kind():
    seen = []

    async def show(name):
        seen.append(name)

    svc = make_learn(from_artists(["Radiohead"]), Catalog(show=show))
    await svc.suggest(NOW.timestamp())
    assert seen == []


# -- 4: small talk user setting ----------------------------------------------------------------------
def test_small_talk_in_catalog():
    s = catalog.get("interests.small_talk")
    assert s.tier == "change" and s.store == "overlay" and s.target == "interests.small_talk"
    assert catalog.check(s, "aus") is False


async def test_small_talk_user_setting_beats_config(tmp_path):
    f = InterestsFeature()
    f.cfg = InterestsConfig(small_talk=True)
    f.base_dir = tmp_path
    f.svc = InterestsService(InterestsStore(":memory:"), clock=lambda: NOW)
    f.svc.add("Radiohead", "artist")
    (hook,) = f.incoming_hooks()
    msg = IncomingMessage("app", "c", "u", "play some Radiohead")
    await hook(msg)
    assert await f.turn_context("app:c", NOW)
    overrides.set_values(tmp_path, {"interests.small_talk": False})
    await hook(msg)
    assert await f.turn_context("app:c", NOW) is None
    f.cfg = InterestsConfig(small_talk=False)
    overrides.set_values(tmp_path, {"interests.small_talk": True})
    await hook(msg)
    assert await f.turn_context("app:c", NOW)


# -- 5: app API --------------------------------------------------------------------------------------
async def test_shared_api(pair, tmp_path):
    log = AppLog(tmp_path / "app.db", keep_events=20)
    devices = DeviceStore(tmp_path / "app.db")
    feat = InterestsFeature()
    feat.svc = pair.a.interests
    feat.ctx = SimpleNamespace(get=lambda n: pair.a if n == "us" else None)
    app = FastAPI()
    chan = AppChannel(log, "42")
    app.include_router(
        app_api_router(chan, devices, features={"interests": True}, extra_routes=[feat.api_routes])
    )
    code, _ = devices.new_code("42")
    token, _ = devices.redeem(code, "Pixel")
    auth = {"Authorization": f"Bearer {token}"}
    it = pair.a.interests.add("Example FC", "team")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        assert (await c.get("/api/v1/interests/shared")).status_code == 401
        r = (await c.get("/api/v1/interests/shared", headers=auth)).json()
        assert r["enabled"] is True and r["partner"] == "Robert" and r["shared"] == []
        r = await c.post(f"/api/v1/interests/{it.id}/share", headers=auth)
        assert r.json()["waiting"][0]["name"] == "Example FC"
        assert (await c.post("/api/v1/interests/99/share", headers=auth)).status_code == 404
        await pair.b.ask_interest_proposals()
        await press(pair, "bob", "Yes")
        r = (await c.get("/api/v1/interests/shared", headers=auth)).json()
        assert [x["name"] for x in r["shared"]] == ["Example FC"]
        assert pair.a.interests.store.find("Example FC").scope == "us"
        bad = await c.post("/api/v1/interests/shared/unshare", headers=auth, json={})
        assert bad.status_code == 400
        r = await c.post("/api/v1/interests/shared/unshare", headers=auth, json={"key": "example fc"})
        assert r.json()["shared"] == []
        gone = await c.post("/api/v1/interests/shared/unshare", headers=auth, json={"key": "zzz"})
        assert gone.status_code == 404
        pair.b.sint.unshare("example fc")
        pair.b.sint.decline("example fc", pair.clock())  # a declined proposal shows up and can be dismissed
        pair.a.sint.propose("Example FC", "team", pair.clock())
        r = (await c.get("/api/v1/interests/shared", headers=auth)).json()
        assert [x["name"] for x in r["declined"]] == ["Example FC"]
        r = await c.post("/api/v1/interests/shared/dismiss", headers=auth, json={"key": "example fc"})
        assert r.json()["declined"] == []
        feat.ctx = SimpleNamespace(get=lambda n: None)
        assert (await c.get("/api/v1/interests/shared", headers=auth)).json()["enabled"] is False
        assert (await c.post(f"/api/v1/interests/{it.id}/share", headers=auth)).status_code == 409
    log.close()
    devices.close()
