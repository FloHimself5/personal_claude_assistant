from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

import httpx

from personal_claude_assistant.board.store import KvStore
from personal_claude_assistant.config import FootballTeamConfig, RoutinesConfig
from personal_claude_assistant.football.client import pick_team, season_of
from personal_claude_assistant.football.service import FootballService
from personal_claude_assistant.routines.compose import render_template
from personal_claude_assistant.tools.football import create_football_server, football_status

BERLIN = ZoneInfo("Europe/Berlin")
TEAMS = [
    {"teamId": 7, "teamName": "Example FC", "shortName": "Example"},
    {"teamId": 8, "teamName": "Example FC II", "shortName": "Example II"},
    {"teamId": 9, "teamName": "Other United", "shortName": "Other"},
]


def team(tid, name, short):
    return {"teamId": tid, "teamName": name, "shortName": short}


def match(home, away, utc, finished, score=None, league="Liga Example 2026/2027"):
    results = []
    if score:
        results = [
            {"resultOrderID": 1, "pointsTeam1": 0, "pointsTeam2": 0},
            {"resultOrderID": 2, "pointsTeam1": score[0], "pointsTeam2": score[1]},
        ]
    return {
        "matchDateTimeUTC": utc,
        "leagueName": league,
        "team1": home,
        "team2": away,
        "matchIsFinished": finished,
        "matchResults": results,
    }


EX, OT, X = team(7, "Example FC", "Example"), team(9, "Other United", "Other"), team(3, "Third SC", "Third")
MATCHES = [
    match(EX, OT, "2026-11-20T18:00:00Z", True, (1, 1)),
    match(OT, EX, "2026-12-05T13:00:00Z", True, (1, 3)),  # last: away win 3–1
    match(EX, X, "2026-12-12T13:00:00Z", False),  # next
    match(X, OT, "2026-12-12T13:00:00Z", False),  # other teams (filter string is fuzzy)
    match(OT, EX, "2027-01-20T13:00:00Z", False),
]


def transport(calls, fail=False):
    def handler(req: httpx.Request) -> httpx.Response:
        calls.append(req.url.path)
        if fail:
            return httpx.Response(500)
        if req.url.path.startswith("/getavailableteams/lg1/"):
            return httpx.Response(200, json=TEAMS)
        if req.url.path.startswith("/getavailableteams/"):
            return httpx.Response(200, json=[team(99, "Somebody", "Some")])
        if req.url.path == "/getmatchdata/lg1/2026/Example FC":
            return httpx.Response(200, json=MATCHES)
        return httpx.Response(404)

    return httpx.MockTransport(handler)


def cfg():
    return [FootballTeamConfig(team="example fc", leagues=["lg1", "cup"])]


def test_season_and_team_pick():
    assert season_of(date(2026, 12, 10)) == 2026
    assert season_of(date(2027, 3, 1)) == 2026
    assert season_of(date(2026, 7, 1)) == 2026
    assert pick_team(TEAMS, "Example") == (7, "Example FC")
    assert pick_team(TEAMS, "example f") == (7, "Example FC")  # substring: shortest wins over "II"
    assert pick_team(TEAMS, "nope") is None


async def test_lines_last_result_next_match_and_id_cache(tmp_path):
    calls: list[str] = []
    kv = KvStore(tmp_path / "s.db")
    svc = FootballService(cfg(), kv, transport(calls))
    now = datetime(2026, 12, 10, 7, 0, tzinfo=UTC)
    lines = await svc.lines(now)
    assert lines == [
        "example fc: W 3–1 at Other (away, Liga Example, Sat 05.12.)",
        "example fc next: Sat 12.12. 14:00 vs Third (home, Liga Example)",
    ]
    assert kv.get("football:team:lg1:2026:example fc") == "7\tExample FC"
    assert kv.get("football:team:cup:2026:example fc") == ""  # miss cached
    calls.clear()
    await svc.lines(now)
    assert not any("getavailableteams" in c for c in calls)  # ids from cache


async def test_today_highlight_and_stale_result(tmp_path):
    svc = FootballService(cfg(), KvStore(tmp_path / "s.db"), transport([]))
    lines = await svc.lines(datetime(2026, 12, 12, 7, 0, tzinfo=UTC))
    assert lines[0].startswith("example fc: W 3–1")
    assert lines[1] == "⚽ example fc next: **TODAY** 14:00 vs Third (home, Liga Example)"
    later = await svc.lines(datetime(2026, 12, 19, 7, 0, tzinfo=UTC))  # result >7 days old, game unfinished
    assert later == ["example fc next: Wed 20.01. 14:00 at Other (away, Liga Example)"]


async def test_api_error_or_nothing_relevant_gives_empty(tmp_path):
    assert await FootballService(cfg(), KvStore(tmp_path / "a.db"), transport([], fail=True)).lines() == []
    svc = FootballService(cfg(), KvStore(tmp_path / "b.db"), transport([]))
    assert await svc.lines(datetime(2027, 3, 1, tzinfo=UTC)) == []  # season over, nothing recent


async def test_collector_and_template(tmp_path):
    from personal_claude_assistant.config import WebConfig
    from personal_claude_assistant.routines import collectors
    from personal_claude_assistant.routines.collectors import CollectCtx
    from personal_claude_assistant.todos.store import TodoStore

    def make_ctx(tmp_path, rc=None, **kw):
        db = tmp_path / "state.db"
        return CollectCtx(
            datetime(2026, 12, 10, 8, 0),
            TodoStore(db),
            None,
            None,
            None,
            None,
            WebConfig(enabled=False),
            rc or RoutinesConfig(),
            KvStore(db),
            **kw,
        )

    rc = RoutinesConfig(football=[{"team": "Example FC", "leagues": ["lg1"]}])
    ctx = make_ctx(tmp_path, rc, transport=transport([]), tz=BERLIN)
    ctx.now = datetime(2026, 12, 10, 8, 0)
    lines = await collectors.football(ctx, "briefing")
    assert lines and lines[0].startswith("Example FC: W 3–1")
    text = render_template("briefing", {"football": lines}, ctx.now)
    assert "**Football**\n• Example FC: W 3–1" in text
    assert await collectors.football(make_ctx(tmp_path), "briefing") is None  # none configured
    failing = make_ctx(tmp_path, rc, transport=transport([], fail=True))
    assert await collectors.football(failing, "briefing") is None
    assert "football" in collectors.KINDS["briefing"]


async def test_tool(tmp_path):
    svc = FootballService(cfg(), KvStore(tmp_path / "s.db"), transport([], fail=True))
    assert "No recent result" in await football_status(svc)
    _, names = create_football_server(svc)
    assert names == ["mcp__football__football_status"]


async def test_football_command():
    from personal_claude_assistant.core.interfaces import IncomingMessage
    from personal_claude_assistant.core.router import Router

    class Svc:
        def __init__(self, lines):
            self._lines = lines

        async def lines(self, now=None):
            return self._lines

    class Chan:
        def __init__(self):
            self.sent = []

        async def send(self, msg):
            self.sent.append(msg.text)

    def msg(text):
        return IncomingMessage(channel="fake", chat_id="c", user_id="1", text=text, message_id="m")

    ch = Chan()
    router = Router(object(), {"fake": ch}, {"fake": {"1"}}, football=Svc(["• Example FC next: Sat"]))  # type: ignore[arg-type]
    await router.handle(msg("/football"))
    assert ch.sent[-1] == "• Example FC next: Sat"
    router.football = Svc([])  # type: ignore[assignment]
    await router.handle(msg("/football"))
    assert ch.sent[-1].startswith("No recent")
