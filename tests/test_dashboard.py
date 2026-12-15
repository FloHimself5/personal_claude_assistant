import asyncio
import json
import logging
from datetime import datetime, timedelta

import pytest
from fakes import FakeAgent
from fastapi.testclient import TestClient

from personal_claude_assistant.config import Settings
from personal_claude_assistant.core.sessions import SessionStore
from personal_claude_assistant.dashboard.app import create_app, resolve_token
from personal_claude_assistant.dashboard.charts import line_chart, stacked_bars
from personal_claude_assistant.dashboard.context import DashboardContext
from personal_claude_assistant.dashboard.health import LogBuffer, install_log_buffer
from personal_claude_assistant.delegation.store import JobStore
from personal_claude_assistant.todos.store import TodoStore
from personal_claude_assistant.usage.events import UsageStore

TOKEN = "test-token-123"


class FakeManager:
    def __init__(self):
        self.cancelled: list[str] = []

    async def cancel(self, job_id):
        self.cancelled.append(job_id)
        return True


@pytest.fixture
def ctx(tmp_path):
    db = tmp_path / "state.db"
    settings = Settings(data_dir=tmp_path)
    settings.delegation.daily_budget_usd = 5.0
    usage = UsageStore(db)
    usage.record(
        "jarvis",
        "k",
        "claude-sonnet-x",
        {
            "input_tokens": 100,
            "cache_read_input_tokens": 300,
            "cache_creation_input_tokens": 100,
            "output_tokens": 50,
        },
        1.25,
    )
    usage.record("agent", "j", "claude-haiku-x", {"input_tokens": 10, "output_tokens": 5}, 0.5, agent="coder")
    jobs = JobStore(db)
    j1 = jobs.create("coder", "refactor the parser module", "discord", "1")
    jobs.update(j1.id, status="running")
    j2 = jobs.create("coder", "write docs", "discord", "1")
    jobs.update(j2.id, status="done", summary="Docs written.", turns=4, cost_usd=0.4, input_tokens=2000)
    jobs.add_approval(j2.id, "Bash", "allow")
    todos = TodoStore(db)
    today = datetime.now().date()
    todos.add("overdue thing", due=(today - timedelta(days=2)).isoformat())
    todos.add("future thing", due=(today + timedelta(days=3)).isoformat())
    todos.add("someday", horizon="long")
    soon = (datetime.now() + timedelta(hours=2)).strftime("%Y-%m-%d %H:%M")
    todos.add("call someone", due=soon)
    sessions = SessionStore(db)
    sessions.record_turn("discord:42", "sid", 0.1, {"input_tokens": 10, "output_tokens": 5})
    buf = LogBuffer()
    c = DashboardContext(
        settings=settings,
        usage_store=usage,
        job_store=jobs,
        registry={},
        todo_store=todos,
        session_store=sessions,
        health=buf,
        token=TOKEN,
        started_at=datetime.now().astimezone(),
        job_manager=FakeManager(),
        agent=FakeAgent(),
        discord_connected=lambda: True,
        sse_tick=0.01,
    )
    c.j1, c.j2 = j1.id, j2.id  # type: ignore[attr-defined]
    return c


@pytest.fixture
def client(ctx):
    with TestClient(create_app(ctx)) as c:
        yield c


@pytest.fixture
def authed(client):
    assert client.get("/login", params={"token": TOKEN}, follow_redirects=False).status_code == 303
    return client


PANELS = ["plan", "glance", "usage", "claudecode", "tasks", "todos", "health"]


def test_requires_cookie(client):
    assert client.get("/").status_code == 401
    for p in PANELS:
        assert client.get(f"/panel/{p}").status_code == 401
    assert client.get("/events").status_code == 401
    assert client.get("/login", params={"token": "wrong"}).status_code == 401
    assert client.get("/static/htmx.min.js").status_code == 200


def test_login_sets_cookie(client):
    r = client.get("/login", params={"token": TOKEN}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/"
    cookie = r.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=lax" in cookie and "max-age=2592000" in cookie
    assert "secure" not in cookie
    assert client.get("/").status_code == 200


def test_pages_send_no_referrer_to_linked_sites(authed):
    for path in ("/", "/panel/glance"):
        assert authed.get(path).headers["referrer-policy"] == "no-referrer", path


def test_index(authed):
    html = authed.get("/").text
    for p in PANELS:
        assert f'hx-get="/panel/{p}"' in html and f"sse:{p}" in html


def test_pages_and_panels_are_not_kept_by_the_browser(authed):
    for path in ("/", "/panel/glance", "/panel/todos", "/health-data"):
        r = authed.get(path)
        assert r.status_code == 200 and "no-store" in r.headers["cache-control"], path
    assert "max-age" in authed.get("/favicon.ico").headers["cache-control"]  # public assets stay cacheable
    assert "no-store" not in authed.get("/static/dashboard.css").headers.get("cache-control", "")


def test_glance(authed):
    html = authed.get("/panel/glance").text
    assert "$1.75" in html  # jarvis 1.25 + agent 0.5
    assert "$5.00" in html and "1 overdue" in html and "call someone" in html
    assert "discord:42" in html and "Fresh start" in html
    assert "1 <small>running" in html


def test_usage(authed):
    html = authed.get("/panel/usage").text
    assert "<svg" in html and "Jarvis" in html and "claude-sonnet-x" in html and "$1.25" in html
    assert "Cache-read share" in html and "59%" in html  # 300 / 510
    assert "<svg" in authed.get("/panel/usage?metric=tokens").text


def test_claudecode(authed):
    assert "not configured" in authed.get("/panel/claudecode").text


def test_claudecode_with_scanner(ctx, tmp_path):
    from personal_claude_assistant.usage.claude_code import CachedScanner, make_classifier

    proj = tmp_path / "projects" / "p"
    proj.mkdir(parents=True)
    ts = datetime.now().astimezone().isoformat()
    line = json.dumps(
        {
            "type": "assistant",
            "timestamp": ts,
            "cwd": "/some/where",
            "requestId": "r1",
            "message": {
                "id": "m1",
                "model": "claude-x",
                "usage": {
                    "input_tokens": 10,
                    "output_tokens": 20,
                    "cache_read_input_tokens": 30,
                    "cache_creation_input_tokens": 0,
                },
            },
        }
    )
    (proj / "s.jsonl").write_text(line + "\n")
    ctx.claude_scanner = CachedScanner(tmp_path / "projects", make_classifier(tmp_path / "ws", {}))
    with TestClient(create_app(ctx)) as c:
        c.get("/login", params={"token": TOKEN})
        html = c.get("/panel/claudecode").text
    assert "tokens only" in html and "Claude Code (you)" in html and "claude-x" in html
    assert "60" in html and "active" in html


def test_tasks(authed, ctx):
    html = authed.get("/panel/tasks").text
    assert "refactor the parser module" in html and "Docs written." in html
    assert html.index("refactor") < html.index("write docs")  # active first
    assert f"/actions/cancel/{ctx.j1}" in html and f"/actions/cancel/{ctx.j2}" not in html
    assert "Bash" in html and "allow" in html


def test_todos(authed):
    html = authed.get("/panel/todos").text
    wanted = ("Overdue", "Next 7 days", "No date — long-term", "overdue thing", "someday")
    for s in (*wanted, "Upcoming reminders", "call someone", "Done"):
        assert s in html


def test_health(authed, ctx):
    ctx.health.emit(logging.LogRecord("x", logging.WARNING, "f", 1, "disk is " + "x" * 400, None, None))
    html = authed.get("/panel/health").text
    assert "Uptime" in html and "disk is" in html and "x" * 301 not in html and "WARN" in html


def test_actions_need_cookie_and_header(client, ctx):
    assert client.post(f"/actions/cancel/{ctx.j1}", headers={"HX-Request": "true"}).status_code == 401
    client.get("/login", params={"token": TOKEN})
    for url in (f"/actions/cancel/{ctx.j1}", "/actions/todo/1/done", "/actions/session/discord:42/fresh"):
        assert client.post(url).status_code == 403
        assert client.get(url, headers={"HX-Request": "true"}).status_code == 405
    assert ctx.job_manager.cancelled == [] and ctx.agent.summaries == []
    assert len(ctx.todo_store.list("open")) == 4


def test_actions(authed, ctx):
    h = {"HX-Request": "true"}
    r = authed.post(f"/actions/cancel/{ctx.j1}", headers=h)
    assert r.status_code == 200 and ctx.job_manager.cancelled == [ctx.j1]
    r = authed.post("/actions/todo/1/done", headers=h)
    assert r.status_code == 200 and "overdue thing" not in r.text
    assert ctx.todo_store.get(1).status == "done"
    r = authed.post("/actions/session/discord:42/fresh", headers=h)
    assert r.status_code == 200 and ctx.agent.summaries == ["discord:42"]
    assert authed.post("/actions/todo/999/done", headers=h).status_code == 404
    assert authed.post("/actions/session/nope/fresh", headers=h).status_code == 404


def test_charts_zero_data():
    svg = stacked_bars(["2026-01-01", "2026-01-02"], ["A"], {}, lambda v: f"{v}", "empty")
    assert "<svg" in svg and "No data" in svg
    assert "<svg" in stacked_bars([], [], {}, str, "none")
    assert "No data" in line_chart(["2026-01-01"], {}, "x")


def test_empty_stores(tmp_path):
    db = tmp_path / "e.db"
    c = DashboardContext(
        settings=Settings(data_dir=tmp_path),
        usage_store=UsageStore(db),
        job_store=JobStore(db),
        registry={},
        todo_store=TodoStore(db),
        session_store=SessionStore(db),
        health=LogBuffer(),
        token=TOKEN,
        started_at=datetime.now().astimezone(),
    )
    with TestClient(create_app(c)) as cl:
        cl.get("/login", params={"token": TOKEN})
        for p in PANELS:
            assert cl.get(f"/panel/{p}").status_code == 200
        assert cl.post("/actions/cancel/x", headers={"HX-Request": "true"}).status_code == 503


def test_unknown_panel(authed):
    assert authed.get("/panel/nope").status_code == 404


async def test_sse_stream(ctx):
    app = create_app(ctx)
    sent: list[dict] = []
    first = asyncio.Event()
    state = {"disconnect": False}

    async def receive():
        if state["disconnect"]:
            return {"type": "http.disconnect"}
        await asyncio.sleep(3600)

    async def send(msg):
        sent.append(msg)
        if msg["type"] == "http.response.body" and msg.get("body"):
            first.set()

    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "GET",
        "path": "/events",
        "raw_path": b"/events",
        "query_string": b"",
        "scheme": "http",
        "server": ("t", 80),
        "client": ("c", 1),
        "root_path": "",
        "headers": [(b"host", b"t"), (b"cookie", f"dashboard_token={TOKEN}".encode())],
    }
    task = asyncio.create_task(app(scope, receive, send))
    await asyncio.wait_for(first.wait(), 5)
    start = next(m for m in sent if m["type"] == "http.response.start")
    assert (b"content-type", b"text/event-stream; charset=utf-8") in start["headers"]
    # change data -> a panel event arrives
    ctx.todo_store.add("new thing")
    for _ in range(100):
        if any(b"event: todos" in m.get("body", b"") for m in sent):
            break
        await asyncio.sleep(0.05)
    assert any(b"event: todos" in m.get("body", b"") for m in sent)
    state["disconnect"] = True
    await asyncio.wait_for(task, 5)


def test_token_resolution(tmp_path, monkeypatch):
    monkeypatch.delenv("DASHBOARD_TOKEN", raising=False)
    t = resolve_token(tmp_path)
    assert len(t) >= 24 and resolve_token(tmp_path) == t
    assert (tmp_path / "dashboard_token").stat().st_mode & 0o777 == 0o600
    monkeypatch.setenv("DASHBOARD_TOKEN", "from-env")
    assert resolve_token(tmp_path) == "from-env"


def test_token_file_is_created_private(tmp_path, monkeypatch):
    """Owner-only from the first moment: the mode must not depend on the later chmod."""
    from pathlib import Path

    monkeypatch.delenv("DASHBOARD_TOKEN", raising=False)
    monkeypatch.setattr(Path, "chmod", lambda self, mode: None)
    resolve_token(tmp_path)
    assert (tmp_path / "dashboard_token").stat().st_mode & 0o077 == 0


def test_log_buffer():
    buf = LogBuffer(capacity=3)
    log = logging.getLogger("dash_test")
    log.addHandler(buf)
    log.setLevel(logging.DEBUG)
    for i in range(5):
        log.info("line %d", i)
    log.debug("hidden")
    log.removeHandler(buf)
    assert [ln.text for ln in buf.recent(10)] == ["line 4", "line 3", "line 2"]
    assert install_log_buffer() is install_log_buffer()
    logging.getLogger().removeHandler(install_log_buffer())


def test_healthz_is_unauthenticated(ctx):
    with TestClient(create_app(ctx)) as c:
        r = c.get("/healthz")
        assert r.status_code == 200 and r.json() == {"ok": True, "ready": True}
        assert c.get("/healthz?ready=1").status_code == 200


def test_healthz_separates_process_up_from_agent_ready(ctx):
    ctx.agent = None
    with TestClient(create_app(ctx)) as c:
        assert c.get("/healthz").json() == {"ok": True, "ready": False}
        assert c.get("/healthz?ready=1").status_code == 503


def test_fingerprints_stable_across_time(ctx, monkeypatch):
    from personal_claude_assistant.dashboard import panels

    async_panels = ("claudecode", "credits", "portfolio", "calendar")
    # Pinned mid-hour: the todos panel is keyed on the clock hour on purpose, so an unpinned clock made
    # this test fail whenever the +47 s crossed an hour boundary.
    base = panels.now_local().replace(minute=10, second=0, microsecond=0)
    monkeypatch.setattr(panels, "now_local", lambda: base)
    before = {p: panels.fingerprint(ctx, p) for p in panels.PANELS if p not in async_panels}
    monkeypatch.setattr(panels, "now_local", lambda: base + timedelta(seconds=47))
    after = {p: panels.fingerprint(ctx, p) for p in before}
    assert before == after


def test_plan_fingerprint_ignores_as_of_time(ctx, monkeypatch):
    from personal_claude_assistant.dashboard import panels

    base = {"label": "5-hour", "percent": 12.0, "resets": "Mon 10:00", "stale": False, "src": "bot"}
    assert panels._plan_key({**base, "as_of_ts": 1, "as_of_ago": "just now"}) == panels._plan_key(
        {**base, "as_of_ts": 999, "as_of_ago": "3 min ago"}
    )


def test_no_scroll_triggered_hx(authed):
    import re
    from pathlib import Path

    tpl = Path(__file__).parent.parent / "src/personal_claude_assistant/dashboard/templates"
    for f in tpl.glob("*.html"):
        for trig in re.findall(r'hx-trigger="([^"]*)"', f.read_text()):
            assert not re.search(r"revealed|intersect|scroll", trig), (f.name, trig)
    assert 'hx-trigger="load, sse:' in authed.get("/").text


def test_chart_containers_fixed_size():
    svg = str(stacked_bars(["2026-01-01"], ["a"], {}, str, "x"))
    assert 'width="700"' in svg and 'height="230"' in svg and "viewBox" in svg
    svg = str(line_chart(["2026-01-01"], {}, "x"))
    assert 'width="700"' in svg and 'height="90"' in svg


class FakeCredits:
    def __init__(self, **over):
        self.est = {
            "currency": "EUR",
            "rate": 0.92,
            "rate_fallback": False,
            "spent_estimate": 3.0,
            "by_source": {"claude_code": 2.0, "jarvis": 0.75, "agents": 0.25},
            "topups_total": 0.0,
            "topups": [],
            "calibration": {"ts": 1_700_000_000.0, "amount": 20.0},
            "remaining_estimate": 17.0,
            "spend_since": datetime(2026, 12, 1, 9, 0).astimezone(),
            "using_now": True,
            **over,
        }

    async def aestimate(self, now=None, fresh=False):
        return self.est


def test_credits_panel(authed, ctx):
    ctx.credits = FakeCredits()
    html = authed.get("/panel/credits").text
    assert "≈ €17.00" in html and "≈ €3.00" in html
    assert "Claude Code (you)" in html and "€2.00" in html and "€0.75" in html and "€0.25" in html
    assert "in use now" in html and "€20.00" in html
    assert 'data-ago data-ts="1700000000"' in html and "/credits set" in html
    assert 'aria-valuenow="67"' in html  # 2.00 / 3.00


def test_credits_panel_empty_and_disabled(authed, ctx):
    assert "disabled" in authed.get("/panel/credits").text
    ctx.credits = FakeCredits(
        spent_estimate=0.0,
        by_source={"claude_code": 0.0, "jarvis": 0.0, "agents": 0.0},
        calibration=None,
        remaining_estimate=0.0,
        using_now=False,
    )
    html = authed.get("/panel/credits").text
    assert "No credits recorded" in html and "Remaining" not in html


async def test_credits_fingerprint_data_only(ctx, monkeypatch):
    from personal_claude_assistant.dashboard import panels

    assert await panels.fingerprint_credits(ctx) == ""
    fake = FakeCredits()
    ctx.credits = fake
    a = await panels.fingerprint_credits(ctx)
    real = panels.now_local
    monkeypatch.setattr(panels, "now_local", lambda: real() + timedelta(seconds=47))
    assert await panels.fingerprint_credits(ctx) == a
    fake.est = {**fake.est, "using_now": False}
    assert await panels.fingerprint_credits(ctx) != a


def _portfolio(tmp_path):
    from personal_claude_assistant.portfolio.quotes import Quote, QuoteService
    from personal_claude_assistant.portfolio.service import PortfolioService
    from personal_claude_assistant.portfolio.store import PortfolioStore

    quotes = {"TEST.DE": Quote("TEST.DE", "Test ETF", 110.0, "EUR", 100.0, 105.0)}

    async def fetch(symbol):
        return quotes[symbol]

    store = PortfolioStore(tmp_path / "state.db")
    store.set("TEST.DE", 10, 120.0, name="Test ETF", currency="EUR")
    return PortfolioService(store, QuoteService(fetch=fetch, ttl=0)), quotes


def test_portfolio_panel(authed, ctx, tmp_path):
    assert "off" in authed.get("/panel/portfolio").text
    ctx.portfolio, _ = _portfolio(tmp_path)
    html = authed.get("/panel/portfolio").text
    assert "Test ETF" in html and "€1,100.00" in html and "€120.00" in html
    assert 'class="r num neg">−€100.00' in html and "−8.3 %" in html  # P/L red
    assert 'class="r num pos">+10.0 %' in html  # day green
    assert 'hx-get="/panel/portfolio"' in authed.get("/").text


async def test_portfolio_fingerprint_data_only(ctx, tmp_path, monkeypatch):
    from personal_claude_assistant.dashboard import panels
    from personal_claude_assistant.portfolio.quotes import Quote

    assert await panels.fingerprint_portfolio(ctx) == ""
    ctx.portfolio, quotes = _portfolio(tmp_path)
    a = await panels.fingerprint_portfolio(ctx)
    real = panels.now_local
    monkeypatch.setattr(panels, "now_local", lambda: real() + timedelta(seconds=47))
    assert await panels.fingerprint_portfolio(ctx) == a
    quotes["TEST.DE"] = Quote("TEST.DE", "Test ETF", 111.0, "EUR", 100.0, 105.0)
    assert await panels.fingerprint_portfolio(ctx) != a


def test_errors_panel(ctx, authed, tmp_path):
    from personal_claude_assistant.dashboard import panels
    from personal_claude_assistant.diagnostics.tracker import ErrorStore

    assert "tracking is off" in authed.get("/panel/errors").text
    assert panels.fingerprint(ctx, "errors") == ""
    ctx.errors = ErrorStore(tmp_path / "state.db")
    assert "No errors" in authed.get("/panel/errors").text
    fp0 = panels.fingerprint(ctx, "errors")
    ctx.errors.record("calendar_g", "fp1", "HTTP 500 from calendar")
    ctx.errors.record("calendar_g", "fp1", "HTTP 500 from calendar")
    html = authed.get("/panel/errors").text
    assert "×2" in html and "calendar_g" in html and "HTTP 500" in html
    assert panels.fingerprint(ctx, "errors") != fp0
    assert 'hx-get="/panel/errors"' in authed.get("/").text


def test_in_app_hides_web_nav(authed):
    """App WebView (UA marker) gets body.in-app, so CSS hides the web nav; browsers keep it"""
    browser = authed.get("/").text
    assert 'class="nav"' in browser and 'class="in-app"' not in browser
    app_ua = {"user-agent": "Mozilla/5.0 (Linux; Android 16) Chrome/140 Mobile JarvisCompanion/0.2.0"}
    assert '<body class="in-app">' in authed.get("/", headers=app_ua).text
    css = authed.get("/static/dashboard.css").text
    assert ".in-app .nav { display: none; }" in css
