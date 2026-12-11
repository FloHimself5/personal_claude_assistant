"""Quiet-hours hold/release, top-3 card, instant ping, briefing line, weekly digest, monthly schedule."""

from contextlib import asynccontextmanager
from datetime import date, datetime

from fakes import DtClock as Clock
from test_routines import make_ctx

from personal_claude_assistant.config import JobWatchConfig, RoutinesConfig
from personal_claude_assistant.core.quiet import QuietHours
from personal_claude_assistant.delegation.bridge import ChatBridge
from personal_claude_assistant.delegation.hold import ResultHold
from personal_claude_assistant.delegation.manager import DelegationLimits, JobManager, RunOutcome
from personal_claude_assistant.delegation.registry import AgentCard, AgentSpec, ItemAction, ItemActions
from personal_claude_assistant.delegation.store import JobStore
from personal_claude_assistant.routines import jobwatch
from personal_claude_assistant.routines.collectors import collect
from personal_claude_assistant.routines.pipeline import Pipeline
from personal_claude_assistant.routines.schedule import parse_schedule

ITEMS = "\n".join(
    f"- id=a{i} | company=Co{i} | role=ML Engineer | location=Essen | fit={f} | tier={t} | why=ok | url=https://x.example/{i}"
    for i, (f, t) in enumerate([(9.2, "A"), (8, "B"), (7.5, "A"), (7, "C"), (6.5, "B")])
)
REPORT = f"""REPORT
status: done
headline: 5 new leads
counts: found=22, new=5, good=5, known=14
items:
{ITEMS}
needs_user:
- none
END"""
EMPTY = (
    "REPORT\nstatus: done\nheadline: No new leads\ncounts: found=12, new=0, known=12\n"
    "items:\n- none\nneeds_user:\n- none\nEND"
)


def sub(tmp_path, name):
    (tmp_path / name).mkdir()
    return tmp_path / name


class Chan:
    name = "fake"

    def __init__(self):
        self.sent = []

    async def send(self, msg):
        self.sent.append((msg.text, msg.card))
        return [f"m{len(self.sent)}"]

    async def send_actions(self, chat_id, text, actions, on_action, reply_to=None, card=None, **kw):
        self.sent.append((text, card))
        return [f"m{len(self.sent)}"]

    @asynccontextmanager
    async def typing(self, chat_id):
        yield


def env(tmp_path, summary, clock, quiet=True):
    ch = Chan()
    bridge = ChatBridge({"fake": ch})
    bridge.now_fn = clock
    if quiet:
        bridge.quiet = QuietHours("22:30", "07:30")
        bridge.hold = ResultHold(tmp_path / "held.json")
    cfg = ItemActions(
        item_title="{company} — {role}",
        item_lines=["fit {fit}", "{why}"],
        actions=[ItemAction(label="Interested"), ItemAction(label="Not for me"), ItemAction(label="Later")],
        max_cards=3,
    )
    reg = {"jobs": AgentSpec(name="jobs", path=tmp_path, card=AgentCard(item_actions=cfg))}

    async def runner(job, spec, prompt, hooks):
        return RunOutcome("s", 1, 0.0, summary=summary)

    mgr = JobManager(reg, JobStore(tmp_path / "s.db"), DelegationLimits(), bridge, runner)
    bridge.manager = mgr
    relays = []

    async def relay(channel, chat, note, actions, card, on_sent=None):
        relays.append(card)

    bridge.relay = relay
    return ch, bridge, mgr, relays


async def run_job(mgr, bridge, scheduled=True):
    job = await mgr.start("jobs", "search", "fake", "C")
    if scheduled:
        bridge.mark_scheduled(job)
    await mgr.wait(job.id)
    return job


# ---- quiet hours -------------------------------------------------------------------------------


def test_quiet_hours_wrap_midnight():
    q = QuietHours("22:30", "07:30")
    assert q.active(datetime(2026, 12, 11, 1, 30)) and q.active(datetime(2026, 12, 11, 23, 0))
    assert not q.active(datetime(2026, 12, 11, 7, 30)) and not q.active(datetime(2026, 12, 11, 12, 0))


async def test_scheduled_result_is_held_at_night_and_released_in_the_morning(tmp_path):
    clock = Clock(datetime.fromisoformat("2026-12-11 01:40"))
    ch, bridge, mgr, relays = env(tmp_path, REPORT, clock)
    job = await run_job(mgr, bridge)
    assert relays == [] and bridge.hold.held == [job.id]
    assert await bridge.release_held() == 0  # still night
    clock.t = datetime(2026, 12, 11, 7, 31)
    assert await bridge.release_held() == 1
    (card,) = relays
    assert [r.text for r in card.rows] == ["Co0 — ML Engineer", "Co1 — ML Engineer", "Co2 — ML Engineer"]
    assert [b.label for b in card.rows[0].buttons] == ["Interested", "Not for me", "Later"]
    assert card.footer == "+2 more · 22 checked, 14 known"
    assert bridge.hold.held == [] and job.id in bridge.released


async def test_briefing_releases_early_with_force(tmp_path):
    clock = Clock(datetime.fromisoformat("2026-12-11 02:00"))
    ch, bridge, mgr, relays = env(tmp_path, REPORT, clock)
    await run_job(mgr, bridge)
    assert await bridge.release_held(force=True) == 1 and len(relays) == 1


async def test_nothing_new_is_not_posted_or_held(tmp_path):
    ch, bridge, mgr, relays = env(tmp_path, EMPTY, Clock(datetime.fromisoformat("2026-12-11 01:40")))
    await run_job(mgr, bridge)
    assert relays == [] and ch.sent == [] and bridge.hold.held == []


async def test_daytime_and_unscheduled_results_post_directly(tmp_path):
    ch, bridge, mgr, relays = env(tmp_path, REPORT, Clock(datetime.fromisoformat("2026-12-11 12:00")))
    await run_job(mgr, bridge)
    assert len(relays) == 1 and bridge.hold.held == []
    ch, bridge, mgr, relays = env(
        sub(tmp_path, "n"), REPORT, Clock(datetime.fromisoformat("2026-12-11 01:40"))
    )
    await run_job(mgr, bridge, scheduled=False)
    assert len(relays) == 1


async def test_hold_survives_restart(tmp_path):
    clock = Clock(datetime.fromisoformat("2026-12-11 01:40"))
    ch, bridge, mgr, relays = env(tmp_path, REPORT, clock)
    job = await run_job(mgr, bridge)
    assert ResultHold(tmp_path / "held.json").held == [job.id]


# ---- instant ping ------------------------------------------------------------------------------


async def ping_env(tmp_path, summary, clock, quiet=False):
    from personal_claude_assistant.board.store import KvStore

    ch, bridge, mgr, relays = env(tmp_path, summary, clock, quiet=quiet)
    pushed = []

    async def push(kind, title, body, url):
        pushed.append((kind, title, url))

    cfg = JobWatchConfig(agent="jobs")
    bridge.finish_hooks.append(
        jobwatch.JobPing(cfg, KvStore(tmp_path / "kv.db"), push, bridge.quiet, clock, bridge.released)
    )
    return bridge, mgr, pushed


async def test_instant_ping_once_per_day_for_fit_9_tier_ab(tmp_path):
    bridge, mgr, pushed = await ping_env(tmp_path, REPORT, Clock(datetime.fromisoformat("2026-12-11 12:00")))
    await run_job(mgr, bridge)
    await run_job(mgr, bridge)
    assert pushed == [("job_ping", "⚡ Great fit: Co0 — ML Engineer", "https://x.example/0")]


async def test_no_ping_for_low_fit_or_tier_c(tmp_path):
    low = REPORT.replace("fit=9.2", "fit=8.9").replace("fit=9.2 | tier=A", "x")
    bridge, mgr, pushed = await ping_env(tmp_path, low, Clock(datetime.fromisoformat("2026-12-11 12:00")))
    await run_job(mgr, bridge)
    tier_c = REPORT.replace("fit=9.2 | tier=A", "fit=9.5 | tier=C")
    bridge, mgr, pushed2 = await ping_env(
        sub(tmp_path, "x"), tier_c, Clock(datetime.fromisoformat("2026-12-12 12:00"))
    )
    await run_job(mgr, bridge)
    assert pushed == [] and pushed2 == []


async def test_no_ping_in_quiet_hours_or_on_release(tmp_path):
    clock = Clock(datetime.fromisoformat("2026-12-11 01:40"))
    bridge, mgr, pushed = await ping_env(tmp_path, REPORT, clock, quiet=True)
    await run_job(mgr, bridge)
    assert pushed == []
    clock.t = datetime(2026, 12, 11, 7, 40)
    await bridge.release_held()
    assert pushed == []  # it is the top of the card now


# ---- briefing line + digest --------------------------------------------------------------------

LEADS = [
    {"checked_date": "2026-12-10", "company": "Nova", "role": "AI Eng", "fit_score": "8.2", "viable": "yes",
     "status": "new", "deadline": "2026-12-12", "url": "https://www.stepstone.example/a"},
    {"checked_date": "2026-12-09", "company": "Beta", "role": "ML Eng", "fit_score": "7", "viable": "yes",
     "status": "interested", "deadline": "2026-12-16", "url": "https://stepstone.example/b"},
    {"checked_date": "2026-12-08", "company": "Gamma", "role": "Data", "fit_score": "7.5", "viable": "yes",
     "status": "later", "deadline": "", "url": "https://other.example/c"},
    {"checked_date": "2026-12-09", "company": "Delta", "role": "Ops", "fit_score": "3", "viable": "no",
     "status": "new", "deadline": "", "url": "https://other.example/d"},
    {"checked_date": "2026-11-01", "company": "Old", "role": "Eng", "fit_score": "9", "viable": "yes",
     "status": "new", "deadline": "", "url": "https://other.example/e"},
]  # fmt: skip
TODAY = date(2026, 12, 11)  # Friday


def test_digest_numbers():
    lines = jobwatch.digest_lines(Pipeline(leads=LEADS), TODAY)
    assert lines == [
        "New fitting leads: 3 (best 8.2)",
        "Interested: 1",
        "Deadlines next week: Nova (Sat), Beta (Wed)",
        "Best source: stepstone.example (2)",
        "Open 'Later': 1 (Gamma)",
    ]


async def test_briefing_line_from_stored_report_and_deadlines(tmp_path):
    from personal_claude_assistant.delegation.report import parse_report

    p = Pipeline(leads=LEADS)
    line = jobwatch.briefing_line(parse_report(REPORT), p, TODAY)
    assert line == "💼 5 new leads (best 9.2) · deadline tomorrow for AI Eng"
    assert jobwatch.briefing_line(parse_report(EMPTY), Pipeline(), TODAY) == "💼 no new leads"
    assert jobwatch.briefing_line(None, Pipeline(), TODAY) is None


async def test_jobs_collector_uses_stored_report_when_agent_set(tmp_path):
    cfg = RoutinesConfig(jobs={"agent": "jobs"})
    ctx = make_ctx(tmp_path, cfg)
    job = ctx.jobs.create("jobs", "search", "fake", "C")
    ctx.jobs.update(job.id, status="done", report=REPORT)
    ctx.now = datetime.fromisoformat(ctx.jobs.get(job.id).updated_at).replace(tzinfo=None)
    facts = await collect("briefing", ctx)
    assert facts["jobs"] == "💼 5 new leads (best 9.2)"


# ---- monthly schedule --------------------------------------------------------------------------


def test_monthly_schedule_runs_on_the_first():
    s = parse_schedule("day1 09:00")
    assert s.last_slot(datetime(2026, 12, 3, 12, 0)) == datetime(2026, 12, 1, 9, 0)
    assert s.next_run(datetime(2026, 12, 3, 12, 0)) == datetime(2027, 1, 1, 9, 0)
