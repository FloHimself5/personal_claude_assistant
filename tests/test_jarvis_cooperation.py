"""Jarvis <-> delegated agents: report contract, relay, details, progress, auto-answer, cards."""

import asyncio
from contextlib import asynccontextmanager

from personal_claude_assistant.core.agent import AgentReply
from personal_claude_assistant.core.interfaces import IncomingMessage
from personal_claude_assistant.core.router import Router
from personal_claude_assistant.delegation.autoanswer import AutoAnswerer, is_approval, parse_answer
from personal_claude_assistant.delegation.bridge import ChatBridge
from personal_claude_assistant.delegation.manager import TASK_PROMPT, DelegationLimits, JobManager, RunOutcome
from personal_claude_assistant.delegation.registry import AgentCard, AgentSpec, Rule, load_registry
from personal_claude_assistant.delegation.report import parse_report, relay_note, summary_text
from personal_claude_assistant.delegation.store import JobStore
from personal_claude_assistant.tools.tasks import agents_prompt, build_task

REPORT = """Sorted the inbox.

```
REPORT
status: partial
headline: Moved 12 mails, 3 skipped
counts: moved=12, skipped=3
actions:
- moved 12 newsletters to Archive
- labelled 4 invoices
needs_user:
- delete old drafts?
next: none
```"""


class Chan:
    """Fake channel with edit + action buttons."""

    name = "fake"

    def __init__(self):
        self.sent: list[tuple[str, str]] = []
        self.edits: list[tuple[str, str]] = []
        self.actions: list[tuple[str, list[str], object]] = []
        self.cards: list[object] = []
        self.progress_calls: list[tuple] = []
        self.n = 0

    async def send(self, msg):
        self.sent.append((msg.chat_id, msg.text))
        self.n += 1
        return [f"m{self.n}"]

    async def edit(self, chat_id, message_id, text):
        self.edits.append((message_id, text))
        return True

    async def progress(self, chat_id, job_id, agent, state, elapsed=0, done=False):
        self.progress_calls.append((job_id, state, done))

    async def send_actions(
        self, chat_id, text, actions, on_action, timeout=86400, once=False, reply_to=None, card=None
    ):
        ids = await self.send(type("M", (), {"chat_id": chat_id, "text": text})())
        self.actions.append((text, actions, on_action))
        self.cards.append(card)
        return ids

    @asynccontextmanager
    async def typing(self, chat_id):
        yield

    async def ask_buttons(self, chat_id, text, options, on_choice, timeout=600):
        pass

    def texts(self):
        return [t for _, t in self.sent]


class Agent:
    def __init__(self, gate=None):
        self.prompts = []
        self.gate = gate

    async def run(self, key, prompt, **kw):
        self.prompts.append((key, prompt))
        if self.gate is not None and len(self.prompts) == 1:
            await self.gate.wait()
        return AgentReply(f"jarvis: {prompt[:20]}")

    def needs_daily_reset(self, key, now):
        return False


def build(tmp_path, runner, rules=None, **bridge_kw):
    ch = Chan()
    bridge = ChatBridge({"fake": ch}, **bridge_kw)
    folder = tmp_path / "p"
    folder.mkdir(parents=True, exist_ok=True)
    reg = {"a": AgentSpec(name="a", path=folder, rules=rules or [])}
    mgr = JobManager(reg, JobStore(tmp_path / "s.db"), DelegationLimits(), bridge, runner)
    bridge.manager = mgr
    return ch, bridge, mgr, reg


async def report_runner(job, spec, prompt, hooks):
    return RunOutcome("s", 1, 0.0, summary=REPORT)


# --- A: report contract ---------------------------------------------------------------------------


def test_parse_report_block():
    r = parse_report(REPORT)
    assert r.structured and r.status == "partial" and r.headline == "Moved 12 mails, 3 skipped"
    assert r.counts == {"moved": "12", "skipped": "3"}
    assert r.actions == ["moved 12 newsletters to Archive", "labelled 4 invoices"]
    assert r.needs_user == ["delete old drafts?"] and r.next == [] and r.details == "Sorted the inbox."
    s = summary_text(r)
    assert s.startswith("Moved 12 mails") and "- labelled 4 invoices" in s and "delete old drafts?" in s


def test_parse_report_tolerant():
    r = parse_report("All done.\nNothing else.")
    assert not r.structured and r.headline == "All done." and summary_text(r) == "All done.\nNothing else."
    r = parse_report("text\nREPORT\nstatus: weird\nheadline: h\ncounts: none\nactions: one thing")
    assert r.structured and r.status == "partial" and r.counts == {} and r.actions == ["one thing"]
    assert parse_report("").headline == ""


def test_task_prompt_has_contract():
    text = TASK_PROMPT.format(task="T")
    assert "REPORT" in text and "needs_user" in text and "progress" in text and text.endswith("Task: T")


async def test_manager_stores_full_report(tmp_path):
    long = REPORT + "\n" + "x" * 3000
    ch, bridge, mgr, _ = build(tmp_path, lambda *a: _outcome(long))
    job = await mgr.start("a", "t", "fake", "D1", quiet=True)
    await mgr.wait(job.id)
    got = mgr.store.get(job.id)
    assert got.report == long  # no cap
    assert got.summary.startswith("Moved 12 mails") and "x" * 50 not in got.summary
    assert bridge.report_of(got).counts["moved"] == "12"
    assert ch.sent == []  # quiet: nothing posted


async def _outcome(text):
    return RunOutcome("s", 1, 0.0, summary=text)


# --- B/C: relay through Jarvis + Details --------------------------------------------------------------


async def test_finished_job_is_relayed_through_jarvis(tmp_path):
    ch, bridge, mgr, _ = build(tmp_path, report_runner)
    agent = Agent()
    router = Router(agent, {"fake": ch}, {"fake": {"u"}}, bridge)
    bridge.relay = router.system_turn
    job = await mgr.start("a", "sort", "fake", "D1")
    await mgr.wait(job.id)
    key, note = agent.prompts[0]
    assert key == "fake:D1" and note.startswith(f"[task {job.id} · a finished] status: partial")
    assert "moved=12" in note and "delete old drafts?" in note and "labelled" not in note
    text, labels, on_action = ch.actions[-1]
    assert text.startswith("jarvis:") and labels == [f"Details · {job.id}"]
    card = ch.cards[-1]
    assert card.subtitle == text and card.accent == "attention" and card.footer == ""
    assert card.kind == "report" and card.header.startswith("🤖 A · ") and card.chip == "needs you"
    await on_action(labels[0])
    assert ch.sent[-1][1] == f"A: \n{REPORT}"
    # reply to the details message is a follow-up for the agent, not Jarvis
    assert mgr.store.job_for_message(f"m{ch.n}") == (job.id, "info")


async def test_relay_waits_for_running_user_turn(tmp_path):
    ch, bridge, mgr, _ = build(tmp_path, report_runner)
    gate = asyncio.Event()
    agent = Agent(gate)
    router = Router(agent, {"fake": ch}, {"fake": {"u"}}, bridge)
    bridge.relay = router.system_turn
    user = asyncio.create_task(
        router.handle(IncomingMessage(channel="fake", chat_id="D1", user_id="u", text="hello"))
    )
    await asyncio.sleep(0.01)
    job = await mgr.start("a", "sort", "fake", "D1")
    await mgr.wait(job.id)
    assert len(agent.prompts) == 1  # queued, not interleaved
    gate.set()
    await user
    assert len(agent.prompts) == 2 and agent.prompts[1][1].startswith(f"[task {job.id}")
    assert ch.actions and ch.actions[-1][1] == [f"Details · {job.id}"]


async def test_fallback_without_relay_and_failure_is_template(tmp_path):
    ch, bridge, mgr, _ = build(tmp_path, report_runner)
    job = await mgr.start("a", "t", "fake", "D1")
    await mgr.wait(job.id)
    assert ch.actions[-1][0].startswith("A: Moved 12 mails")

    async def boom(job, spec, prompt, hooks):
        raise RuntimeError("x")

    called = []
    ch2, bridge2, mgr2, _ = build(tmp_path / "b", boom)
    bridge2.relay = lambda *a: called.append(a)
    job2 = await mgr2.start("a", "t", "fake", "D1")
    await mgr2.wait(job2.id)
    assert not called and "failed: RuntimeError: x" in ch2.sent[-1][1]


def test_relay_note_unstructured():
    note = relay_note("j1", "a", parse_report("just text"))
    assert "report: just text" in note and len(note) < 400


async def test_task_result_tool(tmp_path):
    import personal_claude_assistant.tools.tasks as t

    ch, bridge, mgr, reg = build(tmp_path, report_runner)
    captured = {}
    orig = t.create_sdk_mcp_server
    t.create_sdk_mcp_server = lambda name, tools: captured.update({x.name: x.handler for x in tools}) or {}
    try:
        t.create_task_tools(mgr, bridge, {"fake": ch}, reg, "fake", "D1")
    finally:
        t.create_sdk_mcp_server = orig
    r = await captured["delegate"]({"agent": "a", "goal": "sort", "context": "VIP: boss"})
    job = mgr.store.list()[0]
    assert job.task == "sort\nContext: VIP: boss" and job.id in r["content"][0]["text"]
    await mgr.wait(job.id)
    short = (await captured["task_result"]({"id": job.id}))["content"][0]["text"]
    assert "counts: moved=12, skipped=3" in short and "Sorted the inbox." not in short
    full = (await captured["task_result"]({"id": job.id, "full": True}))["content"][0]["text"]
    assert "Sorted the inbox." in full
    assert (await captured["task_result"]({"id": "zz"}))["content"][0]["text"] == "Unknown task."


# --- D: progress line ------------------------------------------------------------------------------


async def test_progress_line_throttled_and_final(tmp_path):
    async def runner(job, spec, prompt, hooks):
        await hooks.on_tool("mcp__mail__list_messages")
        await hooks.on_tool("mcp__mail__move_messages")  # within the interval: no edit
        await hooks.on_note("3/5 folders")
        return RunOutcome("s", 1, 0.0, summary=REPORT)

    ch, bridge, mgr, _ = build(tmp_path, runner, progress_interval=0.0)
    job = await mgr.start("a", "sort mail", "fake", "D1")
    await bridge.on_started(job)
    await mgr.wait(job.id)
    states = [st for _, st, _ in ch.progress_calls]
    assert states[0] == "Startet" and "list messages" in states[1]
    assert any(st.endswith("· 3/5 folders") for st in states)  # note rides along
    assert ch.progress_calls[-1] == (job.id, "Fertig", True)
    assert ch.edits == [] and not any("started" in t for _, t in ch.sent)  # never a message of its own

    ch, bridge, mgr, _ = build(tmp_path / "slow", runner, progress_interval=60)
    job = await mgr.start("a", "t", "fake", "D1")
    await bridge.on_started(job)
    await mgr.wait(job.id)
    assert len(ch.progress_calls) == 3 and ch.progress_calls[-1][2] is True  # start, first update, final


async def test_progress_quiet_job_posts_nothing(tmp_path):
    async def runner(job, spec, prompt, hooks):
        await hooks.on_tool("Read")
        return RunOutcome("s", 1, 0.0, summary="ok")

    ch, bridge, mgr, _ = build(tmp_path, runner, progress_interval=0.0)
    job = await mgr.start("a", "t", "fake", "D1", quiet=True)
    await mgr.wait(job.id)
    assert ch.sent == [] and ch.edits == []


# --- E: auto-answer ------------------------------------------------------------------------------------


def test_parse_answer_and_approval():
    assert parse_answer("ANSWER: Archive", ["Archive", "Keep"]) == "Archive"
    assert parse_answer("ANSWER: Trash", ["Archive", "Keep"]) is None
    assert parse_answer("ASK_USER", None) is None
    assert parse_answer("ANSWER: `2024`", None) == "2024"
    spec = AgentSpec(name="a", path=".", rules=[Rule(tool="mcp__m__move_messages", action="confirm")])
    assert is_approval(spec, "Shall I move these 12 mails?")
    assert is_approval(None, "May I delete the drafts?")
    assert not is_approval(spec, "Which year should the report cover?")


async def test_auto_answer_flow(tmp_path):
    seen = []

    async def oneshot(prompt, **kw):
        seen.append(prompt)
        return "ANSWER: Archive"

    answers = []

    async def runner(job, spec, prompt, hooks):
        answers.append(await hooks.ask_user("Where do newsletters go?", ["Archive", "Keep"]))
        return RunOutcome("s", 1, 0.0, summary="ok")

    rules = [Rule(tool="mcp__m__move_messages", action="confirm")]
    ch, bridge, mgr, reg = build(tmp_path, runner, rules=rules)
    bridge.auto_answer = AutoAnswerer(oneshot, reg)
    job = await mgr.start("a", "t", "fake", "D1")
    await mgr.wait(job.id)
    assert answers == ["Archive"] and "Options: Archive | Keep" in seen[0]
    note = next(t for t in ch.texts() if "Jarvis answered" in t)
    assert "Archive" in note and "Reply to override" in note
    note_id = next(f"m{i + 1}" for i, t in enumerate(ch.texts()) if "Jarvis answered" in t)
    assert mgr.store.job_for_message(note_id) == (job.id, "auto")


async def test_auto_answer_skips_approvals_and_falls_back(tmp_path):
    calls = []

    async def oneshot(prompt, **kw):
        calls.append(prompt)
        return "ASK_USER"

    rules = [Rule(tool="mcp__m__move_messages", action="confirm")]
    ch, bridge, mgr, reg = build(tmp_path, report_runner, rules=rules, ask_timeout=0.05)
    bridge.auto_answer = AutoAnswerer(oneshot, reg)
    job = mgr.store.create("a", "t", "fake", "D1")
    await bridge.ask_user(job, "OK to move 12 mails to Archive?", ["Yes", "No"])
    assert calls == []  # approval: never sent to the oneshot
    assert ch.actions[-1][1] == ["Yes", "No"]  # option buttons
    task = asyncio.create_task(bridge.ask_user(job, "Which year?", ["2024", "2025"]))
    await asyncio.sleep(0.01)
    assert len(calls) == 1
    await ch.actions[-1][2]("2025")
    assert await task == "2025"


async def test_override_reply_is_sent_after_run(tmp_path):
    release = asyncio.Event()

    async def runner(job, spec, prompt, hooks):
        if prompt.startswith("The user overrides"):
            return RunOutcome("s", 1, 0.0, summary="redone")
        await hooks.ask_user("Which year?")
        await release.wait()
        return RunOutcome("s", 1, 0.0, summary="ok")

    async def oneshot(prompt, **kw):
        return "ANSWER: 2024"

    ch, bridge, mgr, reg = build(tmp_path, runner)
    bridge.auto_answer = AutoAnswerer(oneshot, reg)
    sent = []
    orig_send = mgr.send

    async def spy(job_id, text):
        sent.append(text)
        return await orig_send(job_id, text)

    mgr.send = spy
    job = await mgr.start("a", "t", "fake", "D1")
    await asyncio.sleep(0.02)
    note_id = next(f"m{i + 1}" for i, t in enumerate(ch.texts()) if "Jarvis answered" in t)
    router = Router(Agent(), {"fake": ch}, {"fake": {"u"}}, bridge)
    reply = IncomingMessage(channel="fake", chat_id="D1", user_id="u", text="2025!", reply_to_id=note_id)
    await router.handle(reply)
    assert "noted" in ch.texts()[-1] and sent == []
    release.set()
    await mgr.wait(job.id)
    assert sent and "2025!" in sent[0]


# --- F: agent cards ---------------------------------------------------------------------------------------


def test_cards_render_and_build_task(tmp_path):
    d = tmp_path / "p"
    d.mkdir()
    f = tmp_path / "agents.yaml"
    f.write_text(
        f"agents:\n  mail:\n    path: {d}\n    description: old\n    card:\n      does: Sorts mail\n"
        "      typical_tasks: [sort inbox]\n      needs: date range\n      report_keys: [moved, skipped]\n"
        f"  plain:\n    path: {d}\n    description: Plain agent\n"
    )
    reg = load_registry(f)
    assert reg["mail"].card == AgentCard(
        does="Sorts mail",
        typical_tasks=["sort inbox"],
        needs=["date range"],
        report_keys=["moved", "skipped"],
    )
    text = agents_prompt(reg)
    assert "- mail: Sorts mail | e.g. sort inbox | pass: date range | reports: moved, skipped" in text
    assert "- plain: Plain agent\n" in text
    task = build_task({"goal": "Sort", "scope": "INBOX", "constraints": "no deletes"}, reg["mail"])
    assert task == "Sort\nScope: INBOX\nConstraints: no deletes\nReport counts: moved, skipped"
    assert build_task({"task": "legacy"}) == "legacy" and build_task({}) == ""
