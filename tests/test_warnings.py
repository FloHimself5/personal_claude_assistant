from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import httpx

from personal_claude_assistant.board.store import KvStore
from personal_claude_assistant.config import WarningsConfig
from personal_claude_assistant.routines.collectors import CollectCtx, collect
from personal_claude_assistant.routines.compose import build_card, render_template
from personal_claude_assistant.warnings.service import (
    WarningsService,
    active,
    briefing_line,
    parse_alerts,
)

BERLIN = ZoneInfo("Europe/Berlin")
NOW = datetime(2026, 12, 10, 7, 0, tzinfo=BERLIN)


def alert(aid, severity, event="frost", expires="2026-12-10T18:00:00+01:00"):
    return {
        "id": 1,
        "alert_id": aid,
        "severity": severity,
        "event_en": event,
        "headline_en": f"Official warning of {event}",
        "onset": "2026-12-10T05:00:00+01:00",
        "expires": expires,
        "instruction_en": "Take care.",
    }


def payload(*alerts):
    return {"alerts": list(alerts), "location": {"name": "Example"}}


def transport(data, calls=None):
    def handler(req: httpx.Request) -> httpx.Response:
        if calls is not None:
            calls.append(req)
        assert req.url.path == "/alerts"
        return httpx.Response(200, json=data() if callable(data) else data)

    return httpx.MockTransport(handler)


def test_parse_and_severity_filter():
    alerts = parse_alerts(
        payload(
            alert("a", "minor"),
            alert("b", "severe", "storm"),
            alert("c", "moderate", expires="2026-12-10T06:00:00+01:00"),  # expired
        )
    )
    assert [a.id for a in alerts] == ["a", "b", "c"]
    shown = active(alerts, NOW, "moderate")
    assert [a.id for a in shown] == ["b"]
    assert [a.id for a in active(alerts, NOW)] == ["b", "a"]  # most severe first
    line = briefing_line(shown, NOW, BERLIN)
    assert line == "⚠️ DWD: Storm (severe, until 18:00)"
    assert briefing_line([], NOW, BERLIN) is None


async def test_tick_dedupes_and_forgets_ended(tmp_path):
    kv = KvStore(tmp_path / "s.db")
    current = {"data": payload(alert("x", "severe", "storm"), alert("y", "moderate"))}
    sent: list[str] = []

    async def send(text):
        sent.append(text)

    svc = WarningsService(
        WarningsConfig(enabled=True, lat=1.0, lon=2.0),
        kv,
        send=send,
        tz=BERLIN,
        transport=transport(lambda: current["data"]),
        now_fn=lambda: NOW,
    )
    assert len(await svc.tick()) == 1
    assert "storm" in sent[0].lower() and "severe" in sent[0]
    assert await svc.tick() == []  # same alert: no second note
    current["data"] = payload(alert("y", "moderate"))  # storm ended: quiet
    assert await svc.tick() == []
    assert kv.get("warnings:seen") == "[]"
    current["data"] = payload(alert("z", "extreme", "thunderstorm"))
    assert len(await svc.tick()) == 1


async def test_briefing_degrades_and_uses_locate(tmp_path):
    def boom(req):
        raise httpx.ConnectTimeout("down")

    async def locate():
        return (51.0, 6.0)

    svc = WarningsService(
        WarningsConfig(enabled=True),
        KvStore(tmp_path / "s.db"),
        locate,
        transport=httpx.MockTransport(boom),
        tz=BERLIN,  # the "until 18:00" below is local time: pin it, the host's zone must not matter
        now_fn=lambda: NOW,
    )
    assert await svc.briefing() is None
    calls: list[httpx.Request] = []
    svc.transport = transport(payload(alert("a", "moderate")), calls)
    assert await svc.briefing() == "⚠️ DWD: Frost (moderate, until 18:00)"
    assert calls[0].url.params["lat"] == "51.0"
    assert "Frost" in await svc.status()


async def test_fetch_sends_only_a_coarse_position(tmp_path):
    calls: list[httpx.Request] = []
    svc = WarningsService(
        WarningsConfig(enabled=True, lat=1.0, lon=2.0),
        KvStore(tmp_path / "s.db"),
        transport=transport(payload(), calls),
        now_fn=lambda: NOW,
        here=lambda: (52.123456, 13.987654),  # the phone's exact position
    )
    assert await svc.fetch() == []
    assert dict(calls[0].url.params) == {"lat": "52.12", "lon": "13.99"}
    assert await svc.where() == (52.123456, 13.987654)  # local use keeps the precision


class FakeSvc:
    def __init__(self, line):
        self.line = line

    async def briefing(self):
        return self.line


async def test_briefing_lines_in_card_and_template(tmp_path):
    from personal_claude_assistant.config import RoutinesConfig, WebConfig
    from personal_claude_assistant.todos.store import TodoStore

    ctx = CollectCtx(
        datetime.now(UTC).replace(tzinfo=None),
        TodoStore(tmp_path / "s.db"),
        None,
        None,
        None,
        None,
        WebConfig(),
        RoutinesConfig(),
        KvStore(tmp_path / "s.db"),
    )
    ctx.extra.update(warnings=FakeSvc("⚠️ DWD: Storm (severe)"), transit=FakeSvc("🚆 Dentist 10:00: leave by"))
    facts = await collect("briefing", ctx)
    assert facts["warnings"] == "⚠️ DWD: Storm (severe)"
    assert facts["transit"].startswith("🚆")
    card = build_card("briefing", facts, NOW.replace(tzinfo=None))
    today = next(s for s in card.sections if s.heading == "Today")
    assert today.lines[:2] == ["⚠️ DWD: Storm (severe)", "🚆 Dentist 10:00: leave by"]
    assert "⚠️ DWD: Storm (severe)" in render_template("briefing", facts, NOW.replace(tzinfo=None))
