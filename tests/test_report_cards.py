"""Tiered task report cards: quiet line vs full card, titles, labels, rows, channel rendering."""

from __future__ import annotations

from contextlib import asynccontextmanager

from discord import ui

from personal_claude_assistant.channels.app_ch import AppChannel, card_json, importance
from personal_claude_assistant.channels.app_log import AppLog
from personal_claude_assistant.channels.discord_cards import build_view, card_buttons, quiet_text
from personal_claude_assistant.core.agent import AgentReply
from personal_claude_assistant.core.interfaces import Card, CardButton, CardRow, CardStat, OutgoingMessage
from personal_claude_assistant.core.router import Router
from personal_claude_assistant.delegation.bridge import ChatBridge
from personal_claude_assistant.delegation.manager import DelegationLimits, JobManager, RunOutcome
from personal_claude_assistant.delegation.registry import AgentCard, AgentSpec
from personal_claude_assistant.delegation.report import (
    Report,
    agent_icon,
    agent_label,
    duration_text,
    is_quiet,
    needs_rows,
    parse_report,
    quiet_card,
    report_card,
    report_stats,
    report_title,
    short_title,
)
from personal_claude_assistant.delegation.store import JobStore

MAIL = """Sorted.
```
REPORT
status: done
headline: 1 LinkedIn mail → Netzwerke
counts: moved=1, junk_count=0, skipped=0
actions:
- moved 1 mail
needs_user: none
```"""


def test_icons_labels_durations():
    assert agent_icon("email") == "📬" and agent_icon("jobhunt") == "💼" and agent_icon("debugger") == "🐞"
    assert agent_icon("research") == "🤖" and agent_icon("email", "✉️") == "✉️"
    assert agent_label("job_hunt") == "Job hunt" and agent_label("jobhunt", "Job search") == "Job search"
    assert (
        duration_text(13) == "13 s" and duration_text(130) == "2 min" and duration_text(3720) == "1 h 2 min"
    )


def test_title_shortening():
    assert short_title("Sorted 12 mails.") == "Sorted 12 mails"
    long = "No verified leads tonight; StepStone loaded but every single ad page timed out after retries"
    assert short_title(long) == "No verified leads tonight"
    words = "word " * 30
    t = short_title(words)
    assert len(t) <= 60 and t.endswith("…") and " …" not in t
    assert short_title("# Heading\nbody") == "Heading"
    assert report_title(parse_report("just some text")) == "just some text"
    assert report_title(Report()) == "Task finished"


def test_stats_with_labels_and_zero_rows_hidden():
    r = parse_report(MAIL)
    stats = report_stats(r, ["moved", "junk_count"], {"junk_count": "to trash"})
    assert [(s.value, s.label) for s in stats] == [("1", "moved"), ("0", "to trash"), ("0", "skipped")]
    idle = Report(counts={"moved": "0", "junk_count": "0"}, structured=True)
    assert report_stats(idle, ["moved"]) == []


def test_quiet_vs_full_decision():
    r = parse_report(MAIL)
    assert is_quiet(r)
    assert not is_quiet(r, decisions=True)
    assert not is_quiet(Report(status="partial", structured=True))
    assert not is_quiet(Report(needs_user=["Which folder?"], structured=True))
    assert not is_quiet(Report(needs_reply=[{"uid": "1", "from": "A"}], structured=True))
    assert not is_quiet(Report(important=[{"subject": "Bill"}], structured=True))
    assert not is_quiet(parse_report("free text answer"))  # unstructured: Jarvis relays it
    q = quiet_card("📬", r, "https://box.example/tasks/1")
    assert q.kind == "quiet" and q.title == "📬 1 LinkedIn mail → Netzwerke" and q.url.endswith("/1")
    assert importance("assistant", q.title, card_json(q)) == "low"


def test_full_card_structure_and_rows():
    r = Report(status="done", headline="No verified leads, 3 to check", needs_user=["Run the log script?"])
    row = CardRow("ML Engineer · Acme", "Berlin", [CardButton("Check", "Check · 1")])
    card = report_card("💼 Jobhunt · 2 min", r, [row, *needs_rows(r)], [CardStat("verified", "0")], url="u")
    assert card.kind == "report" and card.chip == "needs you" and card.accent == "attention"
    assert card.footer == "" and card.header == "💼 Jobhunt · 2 min" and card.subtitle == ""
    assert [x.text for x in card.rows] == ["ML Engineer · Acme", "Run the log script?"]
    assert [b.key for b in card.all_buttons()] == ["Open full report", "Check · 1"]  # link + row button
    failed = report_card("h", Report(status="failed", headline="x"))
    assert failed.chip == "failed" and failed.accent == "error"
    d = card_json(card)
    assert d["rows"][0]["buttons"] == [{"label": "Check", "action_id": "Check · 1", "url": ""}]
    assert d["stats"] == [{"label": "verified", "value": "0"}] and d["chip"] == "needs you"


def test_discord_renders_rows_and_quiet_line():
    row = CardRow("Lead A", "Berlin", [CardButton("Check", "Check · 1")])
    card = Card("T", kind="report", header="💼 Jobs · 2 min", chip="needs you", rows=[row, CardRow("Q?")])
    card.stats = [CardStat("found", "3")]
    buttons = card_buttons(card, ["Check · 1", "Details · x"])
    assert [b.key for b in buttons] == ["Details · x"]  # row buttons stay in their row
    view = build_view(card, buttons)
    assert view is not None
    labels = [i.label for i in view.walk_children() if isinstance(i, ui.Button)]
    assert labels == ["Check", "Details · x"]
    texts = [i.content for i in view.walk_children() if isinstance(i, ui.TextDisplay)]
    assert texts[0].startswith("-# 💼 Jobs · 2 min · NEEDS YOU\n## T") and "**3** found" in texts[1]
    done = Card("T", rows=[CardRow("Lead A", buttons=[CardButton("Check", "c")], done="✓ Check")])
    view = build_view(done, [])
    assert view is not None and not [i for i in view.walk_children() if isinstance(i, ui.Button)]
    assert quiet_text(Card("📬 1 mail", kind="quiet", url="https://x.example/t")) == (
        "📬 1 mail · [full report](<https://x.example/t>)"
    )


# ---- app channel ----------------------------------------------------------------------------


class Clock:
    t = 1_000_000.0

    def __call__(self) -> float:
        return self.t


async def test_app_rows_clickable_and_keep_open_edit(tmp_path):
    ch = AppChannel(AppLog(tmp_path / "app.db", keep_events=20, clock=Clock()), "42", clock=Clock())
    clicks: list[str] = []

    async def on_action(key: str) -> None:
        clicks.append(key)

    rows = [
        CardRow("A", buttons=[CardButton("Go", "Go · 1")]),
        CardRow("B", buttons=[CardButton("Go", "Go · 2")]),
    ]
    card = Card("T", kind="report", rows=rows)
    (mid,) = await ch.send_actions("42", "text", ["Go · 1", "Go · 2"], on_action, card=card)
    m = ch.log.message("42", mid)
    assert m["body"]["actions"] == []  # row buttons are placed by the card, not appended
    assert await ch.click("42", mid, "Go · 1") == "ok"
    await ch.drain()
    rows[0] = CardRow("A", done="✓ Go")
    await ch.edit_card("42", mid, Card("T", kind="report", rows=rows), keep_open=True)
    m = ch.log.message("42", mid)
    assert m["body"]["actions_open"] and m["body"]["card"]["rows"][0]["done"] == "✓ Go"
    assert await ch.click("42", mid, "Go · 1") == "unknown"  # answered row
    assert await ch.click("42", mid, "Go · 2") == "ok"
    await ch.drain()
    assert clicks == ["Go · 1", "Go · 2"]
    await ch.edit_card("42", mid, Card("T"))
    assert not ch.log.message("42", mid)["body"]["actions_open"]


async def test_app_low_importance_is_stored(tmp_path):
    ch = AppChannel(AppLog(tmp_path / "app.db", keep_events=20, clock=Clock()), "42", clock=Clock())
    (mid,) = await ch.send(OutgoingMessage("42", "x", importance="low"))
    assert ch.present(ch.log.message("42", mid))["importance"] == "low"


# ---- bridge + router ------------------------------------------------------------------------


class Chan:
    name = "fake"

    def __init__(self):
        self.sent: list[tuple[str, object, list, str | None]] = []

    async def send(self, msg):
        self.sent.append((msg.text, msg.card, [], msg.importance))
        return [f"m{len(self.sent)}"]

    async def send_actions(self, chat_id, text, actions, on_action, reply_to=None, card=None, **kw):
        self.sent.append((text, card, list(actions), kw.get("importance")))
        return [f"m{len(self.sent)}"]

    @asynccontextmanager
    async def typing(self, chat_id):
        yield


def env(tmp_path, summary, spec_kw=None):
    ch = Chan()
    bridge = ChatBridge({"fake": ch})
    bridge.report_base_url = "https://box.example"
    reg = {"email": AgentSpec(name="email", path=tmp_path, **(spec_kw or {}))}

    async def runner(job, spec, prompt, hooks):
        return RunOutcome("s", 1, 0.0, summary=summary)

    mgr = JobManager(reg, JobStore(tmp_path / "s.db"), DelegationLimits(), bridge, runner)
    bridge.manager = mgr
    relays: list[Card | None] = []

    async def relay(channel, chat, note, actions, card, on_sent=None):
        relays.append(card)

    bridge.relay = relay
    return ch, mgr, relays


async def test_quiet_report_is_one_low_line_without_jarvis(tmp_path):
    ch, mgr, relays = env(tmp_path, MAIL, {"icon": "✉️"})
    job = await mgr.start("email", "sort", "fake", "C")
    await mgr.wait(job.id)
    assert relays == []
    text, card, actions, imp = ch.sent[-1]
    assert card.kind == "quiet" and card.title == "✉️ 1 LinkedIn mail → Netzwerke" and imp == "low"
    assert card.url == f"https://box.example/tasks/{job.id}" and actions == []


async def test_full_report_uses_labels_and_header(tmp_path):
    summary = MAIL.replace("needs_user: none", "needs_user:\n- Keep the rule for LinkedIn?")
    card_cfg = AgentCard(report_keys=["moved", "junk_count"], report_labels={"junk_count": "to trash"})
    ch, mgr, relays = env(tmp_path, summary, {"label": "Mail", "card": card_cfg})
    job = await mgr.start("email", "sort", "fake", "C")
    await mgr.wait(job.id)
    (card,) = relays
    assert card.header.startswith("📬 Mail · ") and card.chip == "needs you"
    assert [s.label for s in card.stats] == ["moved", "to trash", "skipped"]
    assert [r.text for r in card.rows] == ["Keep the rule for LinkedIn?"]


class Agent:
    async def run(self, key, prompt, **kw):
        return AgentReply(text="jarvis: one sentence.")

    def needs_daily_reset(self, key, now):
        return False


async def test_router_reports_sent_card_or_none():
    ch = Chan()
    router = Router(Agent(), {"fake": ch}, {"fake": {"u"}})
    got: list[tuple[list[str] | None, Card | None]] = []

    async def on_sent(ids, card):
        got.append((ids, card))

    await router.system_turn("fake", "C", "note", {"A": lambda: None}, Card("T"), on_sent=on_sent)
    (ids, card) = got[0]
    assert ids == ["m1"] and card is not None and card.subtitle == "jarvis: one sentence."
    router._busy.add("fake:C")  # a running turn: the next note is batched
    await router.system_turn("fake", "C", "n1", None, Card("A"), on_sent=on_sent)
    await router.system_turn("fake", "C", "n2", None, Card("B"), on_sent=on_sent)
    router._busy.discard("fake:C")
    await router.system_turn("fake", "C", "n3", None, None)  # runs the batch
    assert got[1:] == [(None, None), (None, None)]  # two cards in one turn: neither shown
