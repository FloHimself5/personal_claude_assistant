"""Interests wave 2d: match-day live mode (I6) and big stock/crypto moves (I8)."""

from datetime import timedelta

import httpx
from fastapi import FastAPI
from test_interests import BERLIN, EX, NOW, OT, Clock, X, make, match, parts  # noqa: F401

from personal_claude_assistant.app_api.api import app_api_router
from personal_claude_assistant.interests.feature import InterestsFeature
from personal_claude_assistant.interests.live import LiveTracker, minute_of
from personal_claude_assistant.interests.sources.base import Poller
from personal_claude_assistant.interests.sources.football import FootballSource
from personal_claude_assistant.interests.sources.markets import MarketSource
from personal_claude_assistant.portfolio.quotes import QuoteService, parse_chart

KICKOFF = NOW.replace(hour=20, minute=30)  # 19:30Z
GOAL1 = {"goalID": 1, "scoreTeam1": 1, "scoreTeam2": 0, "matchMinute": 12, "goalGetterName": "A. Scorer"}
GOAL2 = {"goalID": 2, "scoreTeam1": 2, "scoreTeam2": 0, "matchMinute": 70, "goalGetterName": "B. Scorer"}


def live_api(state):
    def handler(req: httpx.Request) -> httpx.Response:
        path = req.url.path
        if path.startswith("/getavailableteams/lg1/"):
            return httpx.Response(200, json=[EX, OT, X])
        if path.startswith("/getavailableteams/"):
            return httpx.Response(200, json=[])
        if path == "/getmatchdata/lg1/2026/Example FC":
            m = match(EX, X, "2026-12-10T19:30:00Z", state["finished"], state["score"])
            m["goals"] = state["goals"]
            return httpx.Response(200, json=[m])
        return httpx.Response(404)

    return httpx.MockTransport(handler)


async def setup(tmp_path, spoiler=False):
    clock = Clock(KICKOFF - timedelta(minutes=30))
    state = {"finished": False, "score": None, "goals": []}
    svc, _ = make(tmp_path, clock=clock)
    it = svc.add("Example FC", "team", 3, source_ids={"openligadb": {"leagues": ["lg1"]}}, spoiler=spoiler)
    src = FootballSource(svc.store, live_api(state), BERLIN)
    svc.poller = Poller([src], clock=lambda: clock().timestamp())
    svc.store.put_events(await src.poll(it, clock()))
    polled = []

    async def after():
        polled.append(1)
        await svc.poll(force=True)

    svc.live = LiveTracker(src.client, svc.store.events, svc.football_teams, svc.cfg, BERLIN, after)
    return svc, clock, state, polled


def test_minute_estimate():
    assert [minute_of(m) for m in (0.2, 10, 45, 50, 62, 120)] == ["1'", "10'", "45'", "HT", "47'", "90+'"]


async def test_live_window_card_goal_and_final_whistle(tmp_path):
    svc, clock, state, polled = await setup(tmp_path)
    assert await svc.live.tick(clock()) == 0  # 30 min before: outside the 15 min lead
    assert not [i for i in svc.today_items(clock()) if i.get("live")]

    clock.now = KICKOFF - timedelta(minutes=10)
    assert await svc.live.tick(clock()) == 1
    card = [i for i in svc.today_items(clock()) if i.get("live")][0]
    assert "kick-off 20:30" in card["title"]

    clock.now = KICKOFF + timedelta(minutes=30)
    state["goals"] = [GOAL1]
    await svc.live.tick(clock())
    items = svc.today_items(clock())
    live = [i for i in items if i.get("live")]
    assert live[0]["title"] == "Example FC 1–0 Third · 30'"
    assert "A. Scorer 12'" in live[0]["detail"]
    assert not [i for i in items if "play today" in i["title"]]  # replaced by the live card

    clock.now = KICKOFF + timedelta(minutes=115)
    state.update(finished=True, score=(2, 0))
    state["goals"] = [GOAL1, GOAL2]
    assert await svc.live.tick(clock()) == 0
    assert polled == [1]  # one poll so the result reaches For you
    await svc.live.tick(clock())
    assert polled == [1]  # a finished match is not polled again
    assert any(e.type == "result" for e in svc.store.events())


async def test_live_spoiler_hides_score(tmp_path):
    svc, clock, state, _ = await setup(tmp_path, spoiler=True)
    clock.now = KICKOFF + timedelta(minutes=30)
    state["goals"] = [{**GOAL1, "scoreTeam1": 3}]
    await svc.live.tick(clock())
    card = [i for i in svc.today_items(clock()) if i.get("live")][0]
    assert card["title"].startswith("Live — tap to reveal") and card["spoiler"]
    assert "3" not in card["title"] + card["detail"]


async def test_live_api_reveal(parts, tmp_path):  # noqa: F811
    ch, devices = parts
    svc, clock, state, _ = await setup(tmp_path, spoiler=True)
    clock.now = KICKOFF + timedelta(minutes=30)
    state["goals"] = [GOAL1]
    await svc.live.tick(clock())
    feat = InterestsFeature()
    feat.svc = svc
    app = FastAPI()
    app.include_router(
        app_api_router(ch, devices, features={"interests": True}, extra_routes=[feat.api_routes])
    )
    code, _ = devices.new_code("42")
    token, _ = devices.redeem(code, "Pixel")
    auth = {"Authorization": f"Bearer {token}"}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        listed = (await c.get("/api/v1/interests/live", headers=auth)).json()["matches"]
        assert listed[0]["spoiler"] is True and "score" not in listed[0]
        iid = listed[0]["interest_id"]
        full = (await c.get(f"/api/v1/interests/{iid}/live", headers=auth)).json()
        assert full["score"] == "1–0" and full["last_goal"] == "A. Scorer 12'"
        assert (await c.get("/api/v1/interests/99/live", headers=auth)).status_code == 404


def chart(price, prev, high=None, low=None):
    meta = {"regularMarketPrice": price, "currency": "USD", "fiftyTwoWeekHigh": high, "fiftyTwoWeekLow": low}
    data = {"chart": {"result": [{"meta": meta, "indicators": {"quote": [{"close": [prev, price]}]}}]}}
    return parse_chart("X", data)


def market(tmp_path, quote, **kw):
    svc, _ = make(tmp_path)

    async def fetch(sym):
        return quote(sym)

    async def search(query):  # a name that is no ticker is looked up: never through the real search
        return [{"symbol": "NAME.DE", "exchange": "GER"}]

    return svc, MarketSource(svc.store, QuoteService(fetch=fetch, search=search), **kw)


async def test_stock_move_threshold_and_52w(tmp_path):
    svc, src = market(tmp_path, lambda s: chart(106.0, 100.0, high=106.0, low=60.0))
    it = svc.add("ACME", "stock", 2)
    ev = await src.poll(it, NOW)
    assert [e.type for e in ev] == ["move", "high52"]
    assert ev[0].title == "ACME up 6.0 % today (106.00 USD)"
    assert (await src.poll(it, NOW))[0].key == ev[0].key  # same day, same key (deduped)
    svc.store.put_events(ev)
    assert sorted(p.event.type for p in svc.ranked()) == [
        "high52",
        "move",
    ]  # For you (tie order is not defined) ...
    assert not svc.today_items(NOW)  # ... but never My day

    svc, src = market(tmp_path, lambda s: chart(103.0, 100.0, high=120.0, low=60.0))
    assert await src.poll(svc.add("Other Co", "stock", 2), NOW) == []  # +3 % is below 5 %
    svc, src = market(
        tmp_path, lambda s: chart(103.0, 100.0, high=120.0, low=60.0), stock_pct=2.0, week52=False
    )
    assert [e.type for e in await src.poll(svc.add("Third Co", "stock", 2), NOW)] == ["move"]


async def test_crypto_threshold_symbol_and_low(tmp_path):
    seen = []

    def q(sym):
        seen.append(sym)
        return chart(93.0, 100.0, low=93.0)

    svc, src = market(tmp_path, q)
    ev = await src.poll(svc.add("Bitcoin", "stock", 2), NOW)
    assert seen == ["BTC-USD"] and [e.type for e in ev] == ["low52"]  # -7 % is under the 8 % crypto limit
    svc, src = market(tmp_path, lambda s: chart(90.0, 100.0), crypto_pct=8.0)
    ev = await src.poll(svc.add("Ethereum", "stock", 2), NOW)
    assert ev[0].type == "move" and "down 10.0 %" in ev[0].title


async def test_unknown_symbol_and_missing_quote(tmp_path):
    svc, src = market(tmp_path, lambda s: chart(1.0, 1.0))

    async def none(_):
        return []

    src.quotes._search = none
    assert await src.poll(svc.add("Some Long Company Name", "stock", 2), NOW) == []
    svc, src = market(tmp_path, lambda s: (_ for _ in ()).throw(ValueError("x")))
    try:
        await src.poll(svc.add("ACME", "stock", 2), NOW)
        raise AssertionError("expected backoff error")
    except RuntimeError:
        pass
