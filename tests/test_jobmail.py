"""Agent exports, context injection, typed item sets, cross-agent / auto / say actions."""

from datetime import datetime

import pytest
from test_items import CardChan

from personal_claude_assistant.config import RoutinesConfig
from personal_claude_assistant.core.interfaces import SAY_PREFIX
from personal_claude_assistant.delegation.bridge import ChatBridge
from personal_claude_assistant.delegation.exports import ExportError, context_block, read_export, with_context
from personal_claude_assistant.delegation.items import matches, select_all
from personal_claude_assistant.delegation.manager import DelegationLimits, JobManager, RunOutcome
from personal_claude_assistant.delegation.registry import AgentCard, AgentSpec, ItemActions, item_action_sets
from personal_claude_assistant.delegation.store import JobStore
from personal_claude_assistant.routines.service import MAIL_REVIEW_TASK, MAIL_TASK, RoutineService
from personal_claude_assistant.routines.store import RoutineStore

CSV = (
    "date,company,role,folder,status,notes\n"
    "2026-01-01,Acme,Developer,apps/acme,sent,secret note\n"
    "2026-01-02,Beta,QA,apps/beta,rejected 2026-01-05,x\n"
    "2026-01-03,Gamma,Ops,apps/gamma,interview,y\n"
)
EXPORT = {
    "file": "tracker.csv",
    "columns": ["company", "role", "status", "folder"],
    "where": "status!~rejected",
    "label": "Active applications",
}


def jobs_spec(tmp_path, **export):
    folder = tmp_path / "jobs"
    folder.mkdir(exist_ok=True)
    (folder / "tracker.csv").write_text(CSV)
    card = AgentCard(exports={"applications": {**EXPORT, **export}})
    return AgentSpec(name="jobs", path=folder, models={"status": "m"}, card=card)


def test_export_columns_where_and_format(tmp_path):
    spec = jobs_spec(tmp_path)
    rows = read_export(spec, "applications")
    assert rows == [
        {"company": "Acme", "role": "Developer", "status": "sent", "folder": "apps/acme"},
        {"company": "Gamma", "role": "Ops", "status": "interview", "folder": "apps/gamma"},
    ]
    block = context_block({"jobs": spec}, ["jobs.applications", "jobs.nope", "ghost.x"])
    assert "Active applications:\n- Acme — Developer (sent, apps/acme)" in block
    assert "secret" not in block and "Beta" not in block
    assert with_context("Task.", {"jobs": spec}, []) == "Task."
    assert with_context("Task.", {"jobs": spec}, ["jobs.applications"]).startswith("Task.\n\nContext")
    assert len(read_export(jobs_spec(tmp_path, max_rows=1), "applications")) == 1


@pytest.mark.parametrize("bad", ["../outside.csv", "notes.txt", "/etc/hosts", "link.csv"])
def test_export_must_be_csv_inside_folder(tmp_path, bad):
    (tmp_path / "outside.csv").write_text(CSV)
    spec = jobs_spec(tmp_path, file=bad)
    (spec.path / "notes.txt").write_text("a,b\n")
    (spec.path / "link.csv").symlink_to(tmp_path / "outside.csv")
    with pytest.raises(ExportError):
        read_export(spec, "applications")
    assert context_block({"jobs": spec}, ["jobs.applications"]) == ""


def test_export_size_cap(tmp_path):
    spec = jobs_spec(tmp_path, max_kb=1)
    (spec.path / "tracker.csv").write_text(CSV + "x,y,z,w,v,u\n" * 200)
    with pytest.raises(ExportError):
        read_export(spec, "applications")


def test_filter_alternatives_and_contains():
    assert matches({"kind": "Invite"}, "kind==invite|question")
    assert not matches({"kind": "rejection"}, "kind==invite|question")
    assert matches({"kind": "rejection"}, "kind!=invite|question")
    assert matches({"status": "Rejected 2026"}, "status~rejected") and matches({}, "status!~x")


def test_single_dict_and_list_forms():
    one = AgentSpec(name="a", path=".", card=AgentCard(item_actions={"item_filter": "x=1"}))
    many = AgentSpec(
        name="a",
        path=".",
        card=AgentCard(item_actions=[{"filter": "type==a", "title": "{t}"}, {"filter": "type==b"}]),
    )
    assert [s.item_filter for s in item_action_sets(one)] == ["x=1"]
    assert [(s.item_filter, s.item_title) for s in item_action_sets(many)] == [
        ("type==a", "{t}"),
        ("type==b", "{title}"),
    ]
    assert item_action_sets(AgentSpec(name="a", path=".")) == []
    sets = item_action_sets(many)
    groups = select_all(sets, [{"type": "b"}, {"type": "a"}, {"type": "c"}])
    assert [(c.item_filter, len(s.shown)) for c, s in groups] == [("type==a", 1), ("type==b", 1)]


JOB_MAIL = """Sorted.
```
REPORT
status: done
headline: sorted
items:
- type=job_mail | uid=11 | from=HR | company=Acme | role=Developer | folder=apps/acme | kind=invite \
| subject=Interview | summary=Call on Monday
- type=job_mail | uid=12 | from=HR | company=Beta | role=QA | folder=apps/beta | kind=rejection \
| subject=Sorry | summary=No
- type=review | id=5 | from=Shop | subject=Bill | why=invoice
- id=9 | subject=untyped
next: -
```"""

EMAIL_SETS = [
    {
        "filter": "type==job_mail",
        "title": "{company}: {kind}",
        "lines": ["{role}", "{summary}"],
        "actions": [
            {
                "label": "Update status",
                "auto": True,
                "agent": "jobs",
                "mode": "status",
                "goal": "Mail from {company} in {folder}: {kind}.",
                "context_exports": ["jobs.applications"],
            },
            {
                "label": "Draft reply",
                "auto": True,
                "filter": "kind==invite|question",
                "mode": "draft",
                "goal": "Draft reply to uid {uid}.",
            },
            {
                "label": "Draft reply",
                "filter": "kind!=invite|question",
                "mode": "draft",
                "goal": "Draft reply to uid {uid}.",
            },
            {
                "label": "Add to calendar",
                "filter": "kind==invite",
                "say": "Propose a calendar entry from {company}: {summary}",
            },
        ],
    },
    {
        "filter": "type==review",
        "title": "{from} — {subject}",
        "actions": [{"label": "Keep", "goal": "Keep {id}."}],
    },
]


def build(tmp_path, summaries):
    ch = CardChan()
    bridge = ChatBridge({"fake": ch})
    mail_dir = tmp_path / "mail"
    mail_dir.mkdir()
    reg = {
        "email": AgentSpec(
            name="email", path=mail_dir, models={"draft": "m"}, card=AgentCard(item_actions=EMAIL_SETS)
        ),
        "jobs": jobs_spec(tmp_path),
    }
    tasks: list[tuple[str, str, str | None]] = []

    async def runner(job, spec, prompt, hooks):
        tasks.append((job.agent, prompt, job.mode))
        return RunOutcome("s", 1, 0.0, summary=summaries.pop(0) if summaries else "ok")

    mgr = JobManager(reg, JobStore(tmp_path / "s.db"), DelegationLimits(), bridge, runner)
    bridge.manager = mgr
    relays: list[str] = []

    async def relay(channel, chat, note, actions, card, on_sent=None):
        relays.append(note)
        ch.relayed.append((card, actions))
        if on_sent is not None:
            await on_sent(["r1"], card)

    bridge.relay = relay
    return ch, mgr, tasks, relays


async def finish_all(mgr):
    for j in mgr.store.list():
        await mgr.wait(j.id)


async def test_typed_sets_auto_cross_agent_and_say(tmp_path):
    ch, mgr, tasks, relays = build(tmp_path, [JOB_MAIL])
    job = await mgr.start("email", "sort", "fake", "C")
    await mgr.wait(job.id)
    await finish_all(mgr)
    card, acts = ch.relayed[0]
    assert [r.text for r in card.rows] == ["Acme: invite", "Beta: rejection", "Shop — Bill"]
    acme, beta, review = card.rows
    # invite: status + draft started automatically; only the say-button remains
    assert "started automatically: Update status — task" in acme.meta and "Draft reply — task" in acme.meta
    assert [(b.label, b.action) for b in acme.buttons] == [
        ("Add to calendar", SAY_PREFIX + "Propose a calendar entry from Acme: Call on Monday")
    ]
    # rejection: status auto, draft only as a button
    assert "Update status" in beta.meta and "Draft reply —" not in beta.meta
    assert [b.label for b in beta.buttons] == ["Draft reply"]
    assert [b.label for b in review.buttons] == ["Keep"]
    started = sorted((a, m) for a, p, m in tasks[1:])
    assert started == [("email", "draft"), ("jobs", "status"), ("jobs", "status")]
    status_prompt = next(p for a, p, m in tasks if a == "jobs" and "Acme" in p)
    assert "Mail from Acme in apps/acme: invite." in status_prompt
    assert "Active applications:" in status_prompt and "Gamma — Ops" in status_prompt
    assert "3 item(s) are shown" in relays[0]
    # clicking the rejection's button starts a draft job for the email agent
    await acts["Draft reply · 2"]()
    new = mgr.store.list()[0]
    assert new.agent == "email" and new.mode == "draft" and "uid 12" in new.task
    edited = ch.edits[-1][1].rows[1]
    assert "started automatically" in edited.meta and "task" in edited.done


async def test_quiet_job_posts_only_typed_item_cards(tmp_path):
    ch, mgr, tasks, relays = build(tmp_path, [JOB_MAIL])
    job = await mgr.start("email", "sort", "fake", "C", quiet=True)
    await mgr.wait(job.id)
    await finish_all(mgr)
    assert not any(job.id in r for r in relays)  # only the auto-started jobs are relayed
    assert len(ch.item_cards()) == 3
    assert len(mgr.store.list()) == 4  # sort + 2 status + 1 draft (auto)


async def test_quiet_job_ignores_untyped_single_set(tmp_path):
    ch = CardChan()
    bridge = ChatBridge({"fake": ch})
    folder = tmp_path / "a"
    folder.mkdir()
    reg = {"a": AgentSpec(name="a", path=folder, card=AgentCard(item_actions=ItemActions(actions=[])))}

    async def runner(job, spec, prompt, hooks):
        return RunOutcome("s", 1, 0.0, summary=JOB_MAIL)

    mgr = JobManager(reg, JobStore(tmp_path / "s.db"), DelegationLimits(), bridge, runner)
    bridge.manager = mgr
    job = await mgr.start("a", "x", "fake", "C", quiet=True)
    await mgr.wait(job.id)
    assert ch.item_cards() == []


def test_mail_task_texts():
    task = MAIL_TASK.format(since="2026-03-09 20:00")
    assert "type=job_mail" in task and "kind=invite|rejection|question|other" in task
    assert "type=review" in MAIL_REVIEW_TASK


async def test_routines_inject_context_exports(tmp_path):
    ch, mgr, tasks, _ = build(tmp_path, ["ok", "ok"])
    cfg = RoutinesConfig(
        news={"enabled": False},
        briefing={"enabled": False},
        evening={"enabled": False},
        weekly_review={"enabled": False},
        mail_review={"enabled": False},
        mail_summary={"agent": "email", "context_exports": ["jobs.applications"]},
        delegations=[
            {
                "name": "d",
                "agent": "jobs",
                "goal": "Go.",
                "time": "07:00",
                "context_exports": ["jobs.applications"],
            }
        ],
    )
    now = datetime(2026, 3, 10, 7, 0)
    svc = RoutineService(
        cfg, RoutineStore(tmp_path / "r.db"), ch, "MAIN", None, None, mgr, now_fn=lambda: now
    )  # type: ignore[arg-type]
    await svc.run_now("d")
    svc.base_ctx = type(
        "C", (), {"kv": type("KV", (), {"get": lambda s, k: None, "set": lambda s, k, v: None})()}
    )()
    await svc._start_mail()
    by_agent = {j.agent: j.task for j in mgr.store.list()}
    assert by_agent["jobs"].startswith("Go.\n\nContext") and "Acme — Developer" in by_agent["jobs"]
    assert "Nightly automatic sort" in by_agent["email"] and "Active applications:" in by_agent["email"]
