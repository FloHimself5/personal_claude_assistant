import asyncio
import json
import sys
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

from personal_claude_assistant.board.store import KvStore
from personal_claude_assistant.calendar_g.auth import CalendarAuthError
from personal_claude_assistant.config import DoctorConfig, Settings
from personal_claude_assistant.doctor import build_checks
from personal_claude_assistant.doctor.checks import (
    Check,
    check_calendar,
    check_claude,
    check_credits,
    check_discord,
    check_disk,
    check_mcp,
    check_quotes,
    check_weather,
    check_zepp,
    expand,
    latest_event,
    run_check,
)
from personal_claude_assistant.doctor.commands import doctor_command
from personal_claude_assistant.doctor.service import DoctorService, format_results

# --- calendar -----------------------------------------------------------------------------------


async def test_calendar_ok():
    async def ping():
        return {"items": []}

    c = await check_calendar(lambda: True, ping)
    assert c.ok


async def test_calendar_no_token():
    async def ping():
        raise AssertionError("not called")

    c = await check_calendar(lambda: False, ping)
    assert not c.ok and "calendar-auth" in c.fix_hint


async def test_calendar_revoked_refresh_token():
    async def ping():
        raise CalendarAuthError("token refresh failed (RefreshError)")

    c = await check_calendar(lambda: True, ping)
    assert not c.ok
    assert "expired or revoked" in c.detail and c.fix_hint == "run `uv run calendar-auth`"


async def test_calendar_other_error_has_no_auth_hint():
    async def ping():
        raise RuntimeError("Google Calendar 500: backend")

    c = await check_calendar(lambda: True, ping)
    assert not c.ok and c.fix_hint == ""


# --- zepp ---------------------------------------------------------------------------------------


@dataclass
class Day:
    steps: int | None


async def test_zepp_ok_and_failure():
    async def today():
        return [Day(4200)]

    c = await check_zepp(True, today)
    assert c.ok and "4200" in c.detail and "cached" in c.detail

    async def broken():
        raise RuntimeError("login failed (HTTP 401)")

    c = await check_zepp(False, broken)
    assert not c.ok and ".env" in c.fix_hint


# --- MCP ----------------------------------------------------------------------------------------

GOOD_SERVER = """
import json, sys
print("log noise")
req = json.loads(sys.stdin.readline())
info = {"serverInfo": {"name": "fake", "version": "1"}}
print(json.dumps({"jsonrpc": "2.0", "id": req["id"], "result": info}))
sys.stdout.flush()
sys.stdin.read()
"""

BAD_SERVER = """
import sys
sys.stderr.write("Error: MAIL_TOKEN missing\\nmore\\n")
sys.exit(3)
"""


async def test_mcp_initialize_ok(tmp_path: Path):
    script = tmp_path / "srv.py"
    script.write_text(GOOD_SERVER)
    c = await check_mcp("MCP a/mail", {"command": sys.executable, "args": [str(script)]}, tmp_path)
    assert c.ok, c
    assert "fake 1" in c.detail


async def test_mcp_crash_reports_stderr_first_line(tmp_path: Path):
    script = tmp_path / "bad.py"
    script.write_text(BAD_SERVER)
    c = await check_mcp("MCP a/mail", {"command": sys.executable, "args": [str(script)]}, tmp_path)
    assert not c.ok
    assert c.fix_hint == "Error: MAIL_TOKEN missing"


async def test_mcp_command_missing_from_path(tmp_path: Path):
    cfg = {"command": "npx", "args": ["-y", "x"]}
    c = await check_mcp("MCP a/mail", cfg, tmp_path, env={"PATH": str(tmp_path)})
    assert not c.ok and "npx" in c.detail and "PATH" in c.fix_hint


async def test_mcp_timeout(tmp_path: Path):
    script = tmp_path / "silent.py"
    script.write_text("import sys\nsys.stdin.read()\n")
    c = await check_mcp("MCP a/s", {"command": sys.executable, "args": [str(script)]}, tmp_path, timeout=0.1)
    assert not c.ok and "no initialize reply" in c.detail


async def test_mcp_remote_not_probed():
    c = await check_mcp("MCP a/web", {"type": "http", "url": "https://example.invalid"}, None)
    assert c.ok and "not probed" in c.detail


def test_expand_vars():
    assert expand("${HOME}/x ${NOPE:-d}", {"HOME": "/h"}) == "/h/x d"


# --- claude -------------------------------------------------------------------------------------


async def _ver(path: str) -> str:
    return "2.1.0"


async def test_claude_ok_and_stale():
    now = datetime(2026, 1, 10, tzinfo=UTC)
    c = await check_claude(lambda: now - timedelta(hours=2), lambda: "/x/claude", _ver, now=now)
    assert c.ok and "2.1.0" in c.detail and "2 h ago" in c.detail
    c = await check_claude(lambda: now - timedelta(days=9), lambda: "/x/claude", _ver, now=now)
    assert not c.ok and "/login" in c.fix_hint


async def test_claude_cli_missing():
    c = await check_claude(lambda: None, lambda: None, _ver)
    assert not c.ok and "not found" in c.detail


def test_latest_event_picks_newest():
    @dataclass
    class RL:
        updated_at: str

    class Rates:
        def all(self):
            return [RL("2026-01-01T10:00:00+00:00")]

    class Usage:
        def recent(self, n):
            return [{"ts": "2026-01-02T10:00:00+00:00"}]

    assert latest_event(Rates(), Usage()) == datetime(2026, 1, 2, 10, tzinfo=UTC)
    assert latest_event(None, None) is None


# --- credits / quotes / weather ----------------------------------------------------------------


def _est(**kw):
    async def f():
        return {"currency": "EUR", "calibration": {"amount": 5}, "topups": [], **kw}

    return f


async def test_credits_threshold():
    assert (await check_credits(_est(remaining_estimate=5.0), 2.0)).ok
    c = await check_credits(_est(remaining_estimate=1.2), 2.0)
    assert not c.ok and "1.20 EUR" in c.detail
    c = await check_credits(_est(remaining_estimate=0.0, calibration=None), 2.0)
    assert c.ok and "not tracked" in c.detail


async def test_quotes_and_weather():
    @dataclass
    class Q:
        price: float

    async def fetch(sym):
        return Q(101.5)

    assert (await check_quotes(fetch, "ABC")).ok

    async def down(sym):
        raise RuntimeError("HTTP 429")

    assert not (await check_quotes(down, "ABC")).ok

    async def w():
        return {"city": "Town", "min": 1, "max": 7}

    async def none():
        return None

    assert (await check_weather(w)).ok
    assert not (await check_weather(none)).ok


# --- discord ------------------------------------------------------------------------------------


class FakeClient:
    def __init__(self, ready=True, known=("1",)):
        self.ready, self.known = ready, set(known)

    def is_ready(self):
        return self.ready

    def get_channel(self, cid):
        return object() if str(cid) in self.known else None

    async def fetch_channel(self, cid):
        raise RuntimeError("404")


class FakeDiscord:
    def __init__(self, client, names=("briefing",)):
        self.client, self.names = client, set(names)

    async def find_text_channel(self, chat_id, name):
        return "9" if name in self.names else None


async def test_discord_checks():
    assert (await check_discord(FakeDiscord(FakeClient()), ["1"], ["briefing"])).ok
    c = await check_discord(FakeDiscord(FakeClient(ready=False)), ["1"], [])
    assert not c.ok and "not connected" in c.detail
    c = await check_discord(FakeDiscord(FakeClient()), ["1", "2"], [])
    assert not c.ok and "2 not accessible" in c.detail
    c = await check_discord(FakeDiscord(FakeClient()), ["1"], ["dashboard"])
    assert not c.ok and "#dashboard missing" in c.detail


# --- disk ---------------------------------------------------------------------------------------


async def test_disk(tmp_path: Path, monkeypatch):
    free = [50 * 1024**3]  # never the real disk: a full one failed this test
    monkeypatch.setattr("shutil.disk_usage", lambda p: SimpleNamespace(free=free[0]))
    db = tmp_path / "state.db"
    db.write_bytes(b"x" * 1000)
    log = tmp_path / "bot.log"
    log.write_bytes(b"x" * 3000)
    c = await check_disk(db, [log])
    assert c.ok and "db 0.0 MB" in c.detail
    c = await check_disk(db, [log], log_max_mb=0.001)
    assert not c.ok and "bot.log" in c.detail
    free[0] = 1024**3
    c = await check_disk(db, [log])
    assert not c.ok and "only 1.0 GB free" in c.detail


# --- runner / service ---------------------------------------------------------------------------


async def test_run_check_timeout_and_exception():
    async def slow():
        await asyncio.sleep(5)
        return Check("x", True)

    async def boom():
        raise ValueError("bad\nsecond")

    c = await run_check("Slow", slow, timeout=0.05)
    assert not c.ok and "timed out" in c.detail and c.name == "Slow"
    c = await run_check("Boom", boom)
    assert not c.ok and c.detail == "ValueError: bad"


async def test_run_check_masks_personal_data_in_the_detail():
    url = "https://api.example/v1/users/pat%40mail.example/tokens?key=abc123&lat=52.123456"

    async def boom():
        raise OSError(f"403 for url '{url}' (account pat@mail.example)")

    async def fine():
        return Check("x", True, "last sync 5 min ago, 3 calendars, CLI 2.1.30 at 100.64.0.1")

    c = await run_check("Boom", boom)
    assert c.detail.startswith("OSError: 403 for url 'https://api.example/v1/users/<email>/tokens")
    assert "pat" not in c.detail and "abc123" not in c.detail and "52.123456" not in c.detail
    c = await run_check("Fine", fine)
    assert c.detail == "last sync 5 min ago, 3 calendars, CLI 2.1.30 at 100.64.0.1"  # plain text is untouched


class Toggle:
    def __init__(self, ok=True):
        self.ok = ok

    async def __call__(self):
        detail = "fine" if self.ok else "token expired"
        return Check("Google Calendar", self.ok, detail, "run uv run calendar-auth")


def _svc(tmp_path, checks, sent):
    async def send(text):
        sent.append(text)

    return DoctorService(checks, KvStore(tmp_path / "state.db"), send, DoctorConfig(time="07:30"))


async def test_report_dedupes_failures_and_announces_recovery(tmp_path):
    cal = Toggle(ok=False)
    sent: list[str] = []
    svc = _svc(tmp_path, {"Google Calendar": cal}, sent)
    await svc.report()
    assert sent == ["⚠️ Self-check: Google Calendar — token expired → run uv run calendar-auth"]
    await svc.report()  # still failing: not posted again
    assert len(sent) == 1
    cal.ok = True
    await svc.report()
    assert sent[-1] == "✓ Google Calendar works again"
    await svc.report()  # healthy: silent
    assert len(sent) == 2


async def test_dedupe_survives_restart(tmp_path):
    sent: list[str] = []
    await _svc(tmp_path, {"Google Calendar": Toggle(False)}, sent).report()
    await _svc(tmp_path, {"Google Calendar": Toggle(False)}, sent).report()
    assert len(sent) == 1


async def test_all_ok_posts_nothing(tmp_path):
    sent: list[str] = []
    await _svc(tmp_path, {"Google Calendar": Toggle(True)}, sent).report()
    assert sent == []


async def test_tick_runs_once_per_day_after_time(tmp_path):
    sent: list[str] = []
    svc = _svc(tmp_path, {"Google Calendar": Toggle(False)}, sent)
    assert not await svc.tick(datetime(2026, 3, 10, 7, 29))
    assert await svc.tick(datetime(2026, 3, 10, 7, 30))
    assert not await svc.tick(datetime(2026, 3, 10, 9, 0))
    assert await svc.tick(datetime(2026, 3, 11, 8, 0))
    assert len(sent) == 1  # second day: same failure, deduped


async def test_doctor_command_and_last(tmp_path):
    sent: list[str] = []
    svc = _svc(tmp_path, {"Google Calendar": Toggle(False), "Disk": _ok("Disk")}, sent)
    text = await doctor_command(svc)(None, "")
    assert text.splitlines()[0] == "**Self-check** — 1/2 ok"
    assert "✗ Google Calendar — token expired → run uv run calendar-auth" in text
    assert "✓ Disk" in text
    assert sent == []  # /doctor never posts to the channel
    last = svc.last()
    assert last is not None and [c["name"] for c in last["checks"]] == ["Google Calendar", "Disk"]
    assert svc.revision() == last["at"]


def _ok(name):
    async def f():
        return Check(name, True, "ok")

    return f


def test_format_empty():
    assert "nothing" in format_results([])


def test_build_checks_minimal(tmp_path):
    s = Settings(data_dir=tmp_path)
    s.routines.weather.city = None
    checks = build_checks(s, {})
    assert set(checks) == {"Claude", "Disk", "Models", "Platform"}


def test_build_checks_mcp_from_agent_folder(tmp_path):
    from personal_claude_assistant.delegation.registry import AgentSpec

    folder = tmp_path / "agent"
    folder.mkdir()
    (folder / ".mcp.json").write_text(json.dumps({"mcpServers": {"mail": {"command": "npx"}}}))
    spec = AgentSpec(name="email", path=folder, mcp_servers=["mail"])
    checks = build_checks(Settings(data_dir=tmp_path), {}, registry={"email": spec})
    assert "MCP email/mail" in checks
