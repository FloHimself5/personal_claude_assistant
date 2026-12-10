"""Report items with decision buttons, and scheduled delegations."""

from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import datetime

from personal_claude_assistant.config import RoutinesConfig
from personal_claude_assistant.delegation.bridge import ChatBridge
from personal_claude_assistant.delegation.items import matches, render, select
from personal_claude_assistant.delegation.manager import DelegationLimits, JobManager, RunOutcome
from personal_claude_assistant.delegation.registry import AgentCard, AgentSpec, ItemActions
from personal_claude_assistant.delegation.report import Report, parse_report
from personal_claude_assistant.delegation.store import JobStore
from personal_claude_assistant.routines.service import RoutineService
from personal_claude_assistant.routines.store import RoutineStore

REPORT = """Saved the report.
```
REPORT
status: ok
headline: 7 ads assessed
counts: found=7 new=3 good=2
items:
- id=acme-dev | company=Acme | role=Developer | location=Berlin | salary=- | fit=8 | why=Good match | url=https://x.example/a?b=1
- id=beta-qa | company=Beta | role=QA | location=Remote | salary=50k | fit=5 | why=Meh
- id=- | company=Gamma | role=Ops | location=Munich | salary=60k | fit=9 | why=Strong
needs_user: -
END
```"""

ITEM_ACTIONS = {
    "item_filter": "fit>=7",
    "item_title": "{company} — {role}",
    "item_lines": ["{location} · {salary}", "{why}"],
    "actions": [
        {"label": "Interested", "mode": "apply", "goal": "Apply for ads/{id}.md."},
        {"label": "Not for me", "mode": "status", "goal": "Mark lead {id} as rejected."},
        {"label": "Later"},
    ],
}


def test_items_parsed_and_backward_compatible():
    r = parse_report(REPORT)
    assert r.counts == {"found": "7", "new": "3", "good": "2"}
    assert r.needs_user == []
    assert [i["company"] for i in r.items] == ["Acme", "Beta", "Gamma"]
    assert r.items[0]["url"] == "https://x.example/a?b=1" and r.items[0]["fit"] == "8"
    assert Report.from_json(r.to_json()).items == r.items
    old = Report.from_json('{"status": "done", "headline": "h"}')
    assert old is not None and old.items == []
    assert parse_report("```\nREPORT\nstatus: done\nheadline: h\n```").items == []


def test_filter_and_templates():
    assert matches({"fit": "8"}, "fit>=7") and not matches({"fit": "6"}, "fit>=7")
    assert not matches({}, "fit>=7") and matches({"remote": "Yes"}, "remote=yes")
    assert matches({"fit": "7", "remote": "no"}, "fit>=7 and remote!=yes")
    assert render("{location} · {salary}", {"location": "Berlin", "salary": "-"}) == "Berlin"
    assert render("{company} — {role}", {"company": "Acme", "role": "Dev"}) == "Acme — Dev"
    cfg = ItemActions(**{**ITEM_ACTIONS, "max_cards": 1})
    sel = select(cfg, parse_report(REPORT).items)
    assert [i["company"] for i in sel.shown] == ["Acme"]
    assert [i["company"] for i in sel.extra] == ["Gamma"] and sel.filtered_out == 1


class CardChan:
    name = "fake"

    def __init__(self):
        self.sent: list[tuple[str, str, object, dict]] = []
        self.edits: list[tuple[str, object]] = []
        self.keep_open: list[bool] = []
        self.relayed: list[tuple[object, dict]] = []
        """(card, actions) handed to the relay (Jarvis turn)."""

    async def send(self, msg):
        self.sent.append((msg.chat_id, msg.text, msg.card, {}))
        return [f"m{len(self.sent)}"]

    async def send_actions(self, chat_id, text, actions, on_action, reply_to=None, card=None, **kw):
        self.sent.append((chat_id, text, card, {a: on_action for a in actions}))
        return [f"m{len(self.sent)}"]

    async def edit_card(self, chat_id, message_id, card, keep_open=False):
        self.edits.append((message_id, card))
        self.keep_open.append(keep_open)
        return True

    async def wait_ready(self):
        return None

    async def find_text_channel(self, chat_id, name):
        return "B"

    @asynccontextmanager
    async def typing(self, chat_id):
        yield

    def item_cards(self):
        return [(i, s) for i, s in enumerate(self.sent) if s[2] is not None and "/" in s[2].footer]


def build(tmp_path, summaries, max_cards=5):
    ch = CardChan()
    bridge = ChatBridge({"fake": ch})
    folder = tmp_path / "jobs"
    folder.mkdir(exist_ok=True)
    card = AgentCard(item_actions={**ITEM_ACTIONS, "max_cards": max_cards})
    reg = {"jobs": AgentSpec(name="jobs", path=folder, models={"apply": "m-big"}, card=card)}
    tasks: list[tuple[str, str | None]] = []

    async def runner(job, spec, prompt, hooks):
        tasks.append((prompt, job.mode))
        return RunOutcome("s", 1, 0.0, summary=summaries.pop(0) if summaries else "ok")

    mgr = JobManager(reg, JobStore(tmp_path / "s.db"), DelegationLimits(), bridge, runner)
    bridge.manager = mgr
    relays: list[str] = []

    async def relay(channel, chat, note, actions, card, on_sent=None):
        relays.append(note)
        ch.relayed.append((card, actions))
        if on_sent is not None:  # like the router: the card is posted with Jarvis' reply as its paragraph
            await on_sent(["r1"], replace(card, subtitle="Jarvis says it once."))

    bridge.relay = relay
    return ch, bridge, mgr, tasks, relays


async def test_items_become_decision_rows_with_cap_and_relay_note(tmp_path):
    ch, bridge, mgr, _, relays = build(tmp_path, [REPORT], max_cards=1)
    job = await mgr.start("jobs", "search", "fake", "C")
    await mgr.wait(job.id)
    assert ch.item_cards() == []  # no separate item cards any more
    card, acts = ch.relayed[0]
    assert card.kind == "report" and card.chip == "needs you" and card.accent == "attention"
    assert card.footer == "+2 more · 7 checked" and card.title == "7 ads assessed"
    (row,) = card.rows
    assert row.text == "Acme — Developer" and row.meta == "Berlin · Good match"
    assert [b.label for b in row.buttons] == ["Interested", "Not for me", "Later"]
    assert {"Interested · 1", "Not for me · 1", "Later · 1"} <= set(acts)
    assert [(s.label, s.value) for s in card.stats] == [("found", "7"), ("new", "3"), ("good", "2")]
    assert "1 item(s) are shown" in relays[0] and "1 more matching" in relays[0] and "Gamma" in relays[0]
    assert "1 below the filter" in relays[0]


async def test_item_without_id_gets_only_ack_button(tmp_path):
    ch, bridge, mgr, _, _ = build(tmp_path, [REPORT])
    job = await mgr.start("jobs", "search", "fake", "C")
    await mgr.wait(job.id)
    rows = ch.relayed[0][0].rows
    assert [r.text for r in rows] == ["Acme — Developer", "Gamma — Ops"]
    assert [b.label for b in rows[1].buttons] == ["Later"]


async def test_action_starts_delegation_with_formatted_goal(tmp_path):
    ch, bridge, mgr, tasks, _ = build(tmp_path, [REPORT, "applied"])
    job = await mgr.start("jobs", "search", "fake", "C")
    await mgr.wait(job.id)
    acts = ch.relayed[0][1]
    await acts["Interested · 1"]()
    await acts["Interested · 1"]()  # double click: one job only
    jobs = [j for j in mgr.store.list() if j.id != job.id]
    assert len(jobs) == 1 and jobs[0].mode == "apply" and jobs[0].agent == "jobs"
    await mgr.wait(jobs[0].id)
    assert "Apply for ads/acme-dev.md." in tasks[-1][0] and tasks[-1][1] == "apply"
    mid, card = ch.edits[0]
    first, second = card.rows
    assert mid == "r1" and first.buttons == [] and f"task {jobs[0].id} started" in first.done
    assert second.buttons and not second.done and ch.keep_open[0]  # other rows stay usable
    assert card.subtitle == "Jarvis says it once."  # the edit keeps Jarvis' paragraph
    await acts["Not for me · 1"]()  # already decided on this row
    assert len(mgr.store.list()) == 2


async def test_action_without_mode_model_and_later_ack(tmp_path):
    ch, bridge, mgr, tasks, _ = build(tmp_path, [REPORT])
    job = await mgr.start("jobs", "search", "fake", "C")
    await mgr.wait(job.id)
    acts = ch.relayed[0][1]
    await acts["Later · 2"]()
    assert ch.edits[-1][1].rows[1].done == "Saved for later" and ch.edits[-1][1].rows[1].buttons == []
    assert len(mgr.store.list()) == 1
    await acts["Not for me · 1"]()
    last = ch.edits[-1][1]
    assert last.chip == "done" and not ch.keep_open[-1]  # every row answered: card closes
    new = [j for j in mgr.store.list() if j.id != job.id][0]
    await mgr.wait(new.id)
    assert new.mode is None and "Mark lead acme-dev as rejected." in tasks[-1][0]


async def test_scheduled_delegation_fires_once_and_run_now(tmp_path):
    ch, bridge, mgr, tasks, relays = build(tmp_path, [REPORT, "again"])
    cfg = RoutinesConfig(
        news={"enabled": False},
        briefing={"enabled": False},
        evening={"enabled": False},
        weekly_review={"enabled": False},
        mail_review={"enabled": False},
        delegations=[
            {"name": "job_search", "agent": "jobs", "mode": "search", "goal": "Search.", "time": "07:00"}
        ],
    )
    now = datetime(2026, 3, 10, 7, 0)
    svc = RoutineService(
        cfg,
        RoutineStore(tmp_path / "r.db"),
        ch,
        "MAIN",
        None,
        None,
        mgr,
        now_fn=lambda: now,  # type: ignore[arg-type]
    )
    assert "job_search" in svc.overview()
    svc.tick(now)
    svc.tick(now)
    await svc.drain()
    jobs = mgr.store.list()
    assert len(jobs) == 1 and jobs[0].task == "Search." and jobs[0].origin_chat_id == "B"
    assert not jobs[0].quiet and jobs[0].mode is None  # "search" is no model mode of this agent
    await mgr.wait(jobs[0].id)
    assert relays and ch.relayed[0][0].rows  # result relayed with decision rows
    assert await svc.run_now("job_search") == "Done."
    assert len(mgr.store.list()) == 2


def test_bash_command_rules(tmp_path):
    from personal_claude_assistant.delegation.registry import Rule, decide

    spec = AgentSpec(
        name="j",
        path=tmp_path,
        rules=[
            Rule(tool="Bash", action="allow", commands=["./scripts/*", "curl -s https://example.org*"]),
            Rule(tool="Read", action="allow"),
        ],
    )
    assert decide(spec, "Bash", {"command": "./scripts/scan.sh --new"}) == "allow"
    assert decide(spec, "Bash", {"command": "curl -s https://example.org/api?q=1"}) == "allow"
    bad_cmds = ["./scripts/x; rm -rf /", "./scripts/../../bin/x", "./scripts/x | sh"]
    bad_cmds += ["rm x", "./scripts/$(id)"]
    for bad in bad_cmds:
        assert decide(spec, "Bash", {"command": bad}) == "confirm", bad
    assert decide(spec, "Read", {"file_path": "x"}) == "allow"
