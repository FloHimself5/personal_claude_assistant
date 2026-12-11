"""TVmaze source (recorded fixtures, no network), the spoiler flag and the "Watch tonight" My day item."""

import json
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx

from personal_claude_assistant.config import InterestsConfig
from personal_claude_assistant.interests.score import score
from personal_claude_assistant.interests.service import InterestsService
from personal_claude_assistant.interests.sources.tvmaze import RATE_CALLS, TvmazeSource, best_match
from personal_claude_assistant.interests.store import InterestsStore

FIX = Path(__file__).parent / "fixtures" / "tvmaze"
BERLIN = ZoneInfo("Europe/Berlin")
NOW = datetime(2026, 12, 10, 18, 0, tzinfo=BERLIN)


def load(name: str):
    return json.loads((FIX / name).read_text())


class Api:
    def __init__(self) -> None:
        self.paths: list[str] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        self.paths.append(path)
        if path == "/search/shows":
            q = request.url.params["q"]
            return httpx.Response(200, json=load("search.json") if q == "Example Show" else [])
        if path.startswith("/shows/"):
            return httpx.Response(200, json=load(f"show_{path.rsplit('/', 1)[1]}.json"))
        if path.startswith("/schedule"):
            return httpx.Response(200, json=load("schedule.json"))
        return httpx.Response(404)


def make(api: Api | None = None):
    api = api or Api()
    store = InterestsStore(":memory:")
    src = TvmazeSource(store, httpx.MockTransport(api), tz=BERLIN)
    svc = InterestsService(store, InterestsConfig(), sources=[src], tz=BERLIN, clock=lambda: NOW)
    return api, store, src, svc


async def test_resolve_once_and_events():
    api, store, src, svc = make()
    it = svc.add("Example Show", "show", 2)
    events = {e.type: e for e in await src.poll(it, NOW)}
    assert store.get_interest(it.id).source_ids["tvmaze"]["id"] == 101
    assert api.paths.count("/search/shows") == 1
    ep = events["episode"]
    assert "S1E2" in ep.title and "tonight 20:15" in ep.title and "The Turn" in ep.title
    assert events["show_near"].title.startswith("Example Show season 2 starts Sun 13.12.")
    await src.poll(store.get_interest(it.id), NOW)  # id known, answers cached
    assert api.paths.count("/search/shows") == 1 and api.paths.count("/shows/101") == 1


async def test_ambiguous_and_missing_match():
    found = best_match("Example Show", load("search.json"))
    assert found and found[0]["id"] == 101 and found[1] is False  # exact title wins
    assert best_match("Sample", load("search.json"))[1] is True
    _, store, src, svc = make()
    assert await src.poll(svc.add("Nothing Here", "show", 2), NOW) == []


async def test_weights_episode_tonight_and_premiere():
    _, _, src, svc = make()
    it = svc.add("Example Show", "show", 1)
    events = {e.type: e for e in await src.poll(it, NOW)}
    assert score(it, events["episode"], NOW.timestamp()).value >= 0.5  # casual: tonight
    fan = svc.add("Other", "show", 2)
    three_days = datetime(2026, 12, 13, 19, 0, tzinfo=BERLIN).timestamp()
    ev = events["show_near"]
    ev.ts = three_days + 3 * 86400  # premiere in ~6 days: not yet
    assert score(fan, ev, NOW.timestamp()).value < 0.5
    ev.ts = NOW.timestamp() + 3 * 86400  # 3 days before: a fan sees it
    assert score(fan, ev, NOW.timestamp()).value >= 0.5


async def test_ended_and_streaming_released_today():
    _, store, src, svc = make()
    it = svc.add("Streamed Sample", "show", 2, source_ids={"tvmaze": {"id": 201}})
    events = {e.type: e for e in await src.poll(it, NOW)}
    assert events["episode"].title.endswith("released today")
    assert events["show_ended"].title == "Streamed Sample has ended"


async def test_spoiler_hides_episode_title():
    _, store, src, svc = make()
    it = svc.add("Example Show", "show", 3, spoiler=True)
    store.put_events(await src.poll(it, NOW))
    lines = [p.line() for p in svc.ranked() if p.event.type == "episode"]
    assert lines and "The Turn" not in lines[0] and "S1E2 tonight 20:15" in lines[0]
    item = [x for x in svc.today_items(NOW) if x["title"].startswith("Watch tonight")][0]
    assert "The Turn" not in item["title"] and "S1E2 tonight" in item["title"]


async def test_watch_tonight_lists_followed_episodes():
    _, store, src, svc = make()
    it = svc.add("Example Show", "show", 2)
    store.put_events(await src.poll(it, NOW))
    items = [x for x in svc.today_items(NOW) if x["title"].startswith("Watch tonight")]
    assert len(items) == 1 and "S1E2" in items[0]["title"]
    morning = NOW.replace(hour=9)
    assert not [x for x in svc.today_items(morning) if x["title"].startswith("Watch tonight")]


async def test_watch_tonight_picks_need_two_shows_and_genres():
    _, store, src, svc = make()
    svc.add("Example Show", "show", 2)
    a = svc.store.find("Example Show")
    await src.poll(a, NOW)
    assert not [x for x in svc.today_items(NOW) if x["title"].startswith("Watch tonight")]  # one show only
    b = svc.add("Streamed Sample", "show", 2, source_ids={"tvmaze": {"id": 201}})
    await src.poll(b, NOW)  # no episodes stored: picks by genre (Drama, Thriller, Comedy)
    item = [x for x in svc.today_items(NOW) if x["title"].startswith("Watch tonight")][0]
    assert item["detail"].endswith("picks") and "Pick One" in item["title"] and "Pick Two" in item["title"]
    assert "Unrelated" not in item["title"] and "Third Match" not in item["title"]


async def test_rate_limit_waits():
    slept: list[float] = []
    t = [0.0]

    async def sleep(s: float) -> None:
        slept.append(s)
        t[0] += s

    src = TvmazeSource(None, httpx.MockTransport(Api()), tz=BERLIN, clock=lambda: t[0], sleep=sleep)
    for n in range(RATE_CALLS + 1):
        await src._get("/search/shows", q=f"x{n}")
    assert len(slept) == 1 and slept[0] >= 9.9
