"""Email drafting: per-mode models, draft reports, draft buttons, scoped Trash pre-approval, needs_reply."""

from contextlib import asynccontextmanager
from datetime import datetime
from zoneinfo import ZoneInfo

from claude_agent_sdk import PermissionResultAllow

from personal_claude_assistant.calendar_g.client import Event
from personal_claude_assistant.config import RoutinesConfig
from personal_claude_assistant.core.interfaces import IncomingMessage
from personal_claude_assistant.delegation.bridge import ChatBridge
from personal_claude_assistant.delegation.manager import (
    DelegationError,
    DelegationLimits,
    JobManager,
    RunHooks,
    RunOutcome,
)
from personal_claude_assistant.delegation.preapprove import TrashDraft
from personal_claude_assistant.delegation.registry import AgentSpec, Rule, model_for
from personal_claude_assistant.delegation.report import draft_preview, parse_report
from personal_claude_assistant.delegation.store import JobStore
from personal_claude_assistant.routines.drafts import busy_blocks, button_label, draft_task
from personal_claude_assistant.tools.tasks import _agent_line

MOVE = "mcp__gmx__move_messages"
DRAFT_REPORT = """Saved.
```
REPORT
status: done
headline: drafted a reply
counts: none
actions:
- saved draft
needs_user: none
next: none
draft:
  uid: 77
  to: anna@example.com
  subject: Re: Dinner
  body: Hi Anna,

  Thursday works.
  Cheers
```"""


class Chan:
    name = "fake"

    def __init__(self):
        self.sent: list[tuple[str, str]] = []
        self.actions: dict[str, object] = {}

    async def wait_ready(self):
        return None

    async def find_text_channel(self, chat_id, name):
        return "B"

    async def send(self, msg):
        self.sent.append((msg.chat_id, msg.text))
        return [f"m{len(self.sent)}"]

    async def send_actions(
        self, chat_id, text, actions, on_action, timeout=86400, once=False, reply_to=None, card=None
    ):
        self.sent.append((chat_id, text))
        for a in actions:
            self.actions[a] = lambda a=a: on_action(a)
        return [f"m{len(self.sent)}"]

    @asynccontextmanager
    async def typing(self, chat_id):
        yield

    def id_of(self, fragment):
        return next(f"m{i + 1}" for i, (_, t) in enumerate(self.sent) if fragment in t)


def spec(tmp_path, **kw):
    return AgentSpec(
        name="email", path=tmp_path, model="haiku-x", models={"draft": "sonnet-x"},
        rules=[Rule(tool=MOVE, action="confirm"), Rule(tool="mcp__gmx__*", action="allow")], **kw,
    )  # fmt: skip


def build(tmp_path, runner):
    ch = Chan()
    bridge = ChatBridge({"fake": ch})
    mgr = JobManager(
        {"email": spec(tmp_path)}, JobStore(tmp_path / "s.db"), DelegationLimits(), bridge, runner
    )
    bridge.manager = mgr
    return ch, bridge, mgr


# --- per-task model ---------------------------------------------------------------------------


async def test_mode_picks_model_and_is_validated(tmp_path):
    seen = []

    async def runner(job, sp, prompt, hooks):
        seen.append((model_for(sp, job.mode), prompt))
        return RunOutcome("s", 1, 0.0, summary="ok")

    _, _, mgr = build(tmp_path, runner)
    job = await mgr.start("email", "draft a reply", "fake", "D1", quiet=True, mode="draft")
    await mgr.wait(job.id)
    assert seen[0][0] == "sonnet-x" and "draft:" in seen[0][1]  # draft report spec appended
    assert mgr.store.get(job.id).mode == "draft"
    sort = await mgr.start("email", "sort", "fake", "D1", quiet=True)
    await mgr.wait(sort.id)
    assert seen[1][0] == "haiku-x"
    try:
        await mgr.start("email", "x", "fake", "D1", mode="poem")
        raise AssertionError("expected DelegationError")
    except DelegationError as e:
        assert "draft" in str(e)
    opts = mgr._build_options(mgr.store.get(job.id), mgr.registry["email"], hooks=None)
    assert opts.model == "sonnet-x"
    assert "modes: draft=sonnet-x" in _agent_line("email", mgr.registry["email"])


# --- report -----------------------------------------------------------------------------------


def test_report_parses_draft_and_needs_reply():
    r = parse_report(DRAFT_REPORT)
    assert r.draft == {"uid": "77", "to": "anna@example.com", "subject": "Re: Dinner",
                       "body": "Hi Anna,\n\nThursday works.\nCheers"}  # fmt: skip
    assert r.actions == ["saved draft"] and r.next == []
    r2 = parse_report(
        "```\nREPORT\nstatus: done\nheadline: 5 new\nneeds_reply:\n"
        "- uid=42 | from=Anna | subject=Dinner? | why=asks for a date\n- no uid here\nnext: none\n```"
    )
    assert r2.needs_reply == [{"uid": "42", "from": "Anna", "subject": "Dinner?", "why": "asks for a date"}]
    assert r2.draft is None
    unknown = parse_report(
        "```\nREPORT\nstatus: done\nheadline: h\ndraft:\n  uid: unknown\n  subject: S\n```"
    )
    assert unknown.draft == {"subject": "S"}
    long = draft_preview({"to": "a", "subject": "s", "body": "x" * 3000})
    assert len(long) < 1300 and long.endswith("…")


# --- buttons -> follow-ups ------------------------------------------------------------------


async def test_draft_buttons_send_followups_with_preapproval(tmp_path):
    prompts = []

    async def runner(job, sp, prompt, hooks):
        prompts.append(prompt)
        return RunOutcome("s", 1, 0.0, summary=DRAFT_REPORT)

    ch, bridge, mgr = build(tmp_path, runner)
    job = await mgr.start("email", "draft", "fake", "D1", mode="draft")
    await mgr.wait(job.id)
    assert any("✉️ Draft saved — To: anna@example.com" in t and "Thursday works." in t for _, t in ch.sent)
    assert {"Done", "Revise", "Discard"} <= set(ch.actions)

    await ch.actions["Done"]()
    assert "kept in Drafts" in ch.sent[-1][1] and len(prompts) == 1

    await ch.actions["Discard"]()
    assert mgr._preapproved[job.id][0].uid == "77"
    await mgr.wait(job.id)
    assert "Trash" in prompts[-1] and "uid 77" in prompts[-1]

    await ch.actions["Revise"]()
    assert "Reply to this message" in ch.sent[-1][1]
    from personal_claude_assistant.core.router import Router

    class Agent:
        async def run(self, *a, **kw):
            raise AssertionError("must not reach the master agent")

    router = Router(Agent(), {"fake": ch}, {"fake": {"u"}}, bridge)
    reply = IncomingMessage("fake", "D1", "u", "make it shorter", reply_to_id=ch.id_of("Reply to this"))
    await router.handle(reply)
    await mgr.wait(job.id)
    assert "Revise the draft" in prompts[-1] and "make it shorter" in prompts[-1] and "Trash" in prompts[-1]


# --- scoped Trash pre-approval ----------------------------------------------------------------


async def test_trash_preapproval_consumed_once_and_scoped(tmp_path):
    _, _, mgr = build(tmp_path, None)
    job = mgr.store.create("email", "t", "fake", "D1")
    asked = []

    async def approve(tool_name, tool_input):
        asked.append(tool_input)
        return "deny"

    cut = mgr._build_options(
        job, mgr.registry["email"], RunHooks(ask_user=None, request_approval=approve)
    ).can_use_tool
    trash = {"uids": [77], "mailbox": "Entwürfe", "destination": "Gelöscht"}
    mgr._preapproved[job.id] = [TrashDraft(uid="77")]
    # other moves are not covered
    for bad in (
        {**trash, "destination": "Archiv"},
        {**trash, "uids": [78]},
        {**trash, "uids": [77, 78]},
        {**trash, "mailbox": "INBOX"},
        {**trash, "mode": "copy"},
    ):
        assert not isinstance(await cut(MOVE, bad, None), PermissionResultAllow)
    assert len(asked) == 5
    assert isinstance(await cut(MOVE, trash, None), PermissionResultAllow)
    assert len(asked) == 5  # no prompt
    # the server's confirm-token repeat of the same move is covered once, then it is spent
    assert isinstance(await cut(MOVE, {**trash, "confirm_token": "t"}, None), PermissionResultAllow)
    assert not mgr._preapproved[job.id]
    assert not isinstance(await cut(MOVE, trash, None), PermissionResultAllow)
    assert len(asked) == 6


def test_trash_preapproval_without_uid_still_single_draft():
    p = TrashDraft()
    ok = {"uids": "12", "mailbox": "Drafts", "destination": "INBOX/Trash"}
    assert p.matches(MOVE, ok)
    assert not p.matches(MOVE, {**ok, "uids": "12,13"})
    assert not p.matches("mcp__gmx__save_draft", ok)


async def test_preapproval_dropped_when_run_ends(tmp_path):
    async def runner(job, sp, prompt, hooks):
        return RunOutcome("s", 1, 0.0, summary="ok")

    _, _, mgr = build(tmp_path, runner)
    job = await mgr.start("email", "t", "fake", "D1", quiet=True)
    await mgr.wait(job.id)
    assert await mgr.send(job.id, "discard", preapprove=TrashDraft(uid="1")) == "Sent."
    await mgr.wait(job.id)
    assert job.id not in mgr._preapproved


# --- proactive needs_reply buttons --------------------------------------------------------------

MAIL_REPORT = (
    "```\nREPORT\nstatus: done\nheadline: 4 new\nneeds_reply:\n"
    "- uid=42 | from=Anna | subject=Dinner? | why=asks for a date\n"
    "- uid=43 | from=Bob | subject=Contract | why=asks to confirm\nnext: none\n```"
)


class FakeAgent:
    async def oneshot(self, prompt, *, source, ref, model=None):
        return "phrased"


class FakeCal:
    tz = ZoneInfo("Europe/Berlin")

    async def events(self, start, end):
        tz = self.tz
        return [
            Event("1", "c", "C", "Dentist", datetime(2026, 3, 10, 9, 0, tzinfo=tz),
                  datetime(2026, 3, 10, 10, 0, tzinfo=tz)),
            Event("2", "c", "C", "Trip", datetime(2026, 3, 12).date(), datetime(2026, 3, 13).date()),
        ]  # fmt: skip


async def test_briefing_draft_reply_buttons(tmp_path):
    from test_routines import Clock, make_ctx

    from personal_claude_assistant.routines.service import RoutineService
    from personal_claude_assistant.routines.store import RoutineStore

    prompts = []

    async def runner(job, sp, prompt, hooks):
        prompts.append((job.mode, prompt))
        return RunOutcome("s", 1, 0.0, summary=MAIL_REPORT if job.quiet else "ok")

    ch, bridge, mgr = build(tmp_path, runner)
    cfg = RoutinesConfig(news={"enabled": False}, mail_summary={"agent": "email"})
    clock = Clock("2026-03-10 08:00")
    ctx = make_ctx(tmp_path, cfg)
    ctx.calendar = FakeCal()
    svc = RoutineService(cfg, RoutineStore(tmp_path / "r.db"), ch, "MAIN", ctx, FakeAgent(), mgr,
                         now_fn=clock, poll_seconds=0.01)  # fmt: skip
    await svc.run_now("briefing")
    assert "needs_reply" in prompts[0][1]  # the summary task asks for it
    labels = [a for a in ch.actions if a.startswith("✍️ Draft reply")]
    assert labels == ["✍️ Draft reply: Anna – Dinner?", "✍️ Draft reply: Bob – Contract"]
    await ch.actions[labels[0]]()
    await ch.actions[labels[0]]()  # second click: no second job
    drafts = [j for j in mgr.store.list() if j.mode == "draft"]
    assert len(drafts) == 1
    await mgr.wait(drafts[0].id)
    mode, prompt = prompts[-1]
    assert mode == "draft" and "Draft a reply to uid 42" in prompt
    assert "Tue 10.03. 09:00–10:00" in prompt and "Thu 12.03. all day" in prompt and "Dentist" not in prompt


async def test_busy_blocks_and_labels():
    assert await busy_blocks(None, datetime(2026, 3, 10)) is None
    assert len(button_label({"uid": "1", "from": "x" * 100})) == 80
    assert "Context" not in draft_task({"uid": "1"}, None)


def test_trash_review_task_learns_from_edits():
    from personal_claude_assistant.routines.service import MAIL_REVIEW_TASK

    assert "style.md" in MAIL_REVIEW_TASK and "Sent" in MAIL_REVIEW_TASK
