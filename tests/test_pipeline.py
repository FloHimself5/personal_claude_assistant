"""Pipeline facts from agent exports: buckets, briefing line, weekly stats, collector, panel, card wiring."""

from datetime import date, datetime

import pytest
from fastapi.testclient import TestClient
from test_dashboard import TOKEN, ctx  # noqa: F401  (fixture)
from test_routines import make_ctx

from personal_claude_assistant.config import RoutinesConfig
from personal_claude_assistant.core.interfaces import SAY_PREFIX
from personal_claude_assistant.dashboard import panels
from personal_claude_assistant.dashboard.app import create_app
from personal_claude_assistant.delegation.items import available, button_for, goal_for
from personal_claude_assistant.delegation.registry import AgentCard, AgentSpec, ItemAction, ItemActions
from personal_claude_assistant.routines import pipeline
from personal_claude_assistant.routines.collectors import collect
from personal_claude_assistant.routines.compose import build_card, render_template, split_prose
from personal_claude_assistant.routines.pipeline import Pipeline, bucket

TODAY = date(2026, 3, 10)

TRACKER = (
    "date,company,role,folder,status,deadline,url,notes,sent,updated\n"
    "2026-02-01,Acme,Developer,done/acme,sent 2026-02-20,,u,secret,2026-02-20,2026-02-20\n"
    "2026-02-01,Beta,QA,done/beta,rejected,,u,x,2026-02-25,2026-03-09\n"
    "2026-02-01,Gamma,Ops,done/gamma,interview,,u,x,2026-03-01,2026-03-05\n"
    "2026-03-05,Delta,Data,delta,draft ready,2026-03-14,u,x,,\n"
    "2026-03-06,Eps,ML,done/eps,sent 2026-03-08 (StepStone),,u,x,,\n"
    "2026-03-01,Zeta,PM,zeta,dropped (poor fit),2026-03-12,u,x,,\n"
)
LEADS = (
    "checked_date,company,role,fit_score,viable,status,deadline,description\n"
    "2026-03-09,Nova,AI Eng,8,yes,new,2026-03-20,long text\n"
    "2026-03-01,Old,Eng,7,yes,new,2026-03-11,x\n"
    "2026-03-10,Nope,Eng,3,no,new,,x\n"
)


def spec(tmp_path) -> AgentSpec:
    folder = tmp_path / "jobs"
    folder.mkdir(exist_ok=True)
    (folder / "tracker.csv").write_text(TRACKER)
    (folder / "leads.csv").write_text(LEADS)
    exports = {
        "tracker": {
            "file": "tracker.csv",
            "columns": ["date", "company", "role", "status", "deadline", "sent", "updated"],
        },
        "leads": {
            "file": "leads.csv",
            "columns": ["checked_date", "company", "role", "fit_score", "status", "deadline"],
            "where": "viable==yes and status~new",
        },
    }
    return AgentSpec(name="jobs", path=folder, card=AgentCard(exports=exports))


REFS = ["jobs.tracker", "jobs.leads"]


@pytest.mark.parametrize(
    ("status", "want"),
    [
        ("", "new"),
        ("new", "new"),
        ("created", "drafting"),
        ("draft ready", "drafting"),
        ("sent 2026-12-08 (StepStone)", "sent"),
        ("confirmation received", "sent"),
        ("Interview scheduled", "interview"),
        ("offer", "offer"),
        ("rejected 2026-12-20", "rejected"),
        ("Absage", "rejected"),
        ("withdrawn", "closed"),
        ("dropped (poor fit, 2026-12-08)", "closed"),
        ("rejected_by_user", "closed"),
        ("something odd", "drafting"),
    ],
)
def test_bucket(status, want):
    assert bucket(status) == want


def test_dates_fall_back_to_status_text():
    assert pipeline.parse_date("2027-01-02 (valid through)") == date(2027, 1, 2)
    assert pipeline.parse_date("unclear") is None
    assert pipeline.sent_on({"status": "sent 2026-03-08 (StepStone)"}) == date(2026, 3, 8)
    assert pipeline.sent_on({"status": "interview"}) is None
    assert pipeline.updated_on({"status": "rejected 2026-03-09", "date": "2026-01-01"}) == date(2026, 3, 9)


def test_load_splits_leads_and_filters(tmp_path):
    p = pipeline.load({"jobs": spec(tmp_path)}, REFS + ["jobs.missing", "ghost.x"])
    assert p is not None
    assert [r["company"] for r in p.leads] == ["Nova", "Old"]
    assert len(p.apps) == 6 and "notes" not in p.apps[0]
    assert pipeline.load({"jobs": spec(tmp_path)}, ["jobs.missing"]) is None


def test_briefing_line(tmp_path):
    p = pipeline.load({"jobs": spec(tmp_path)}, REFS)
    f = pipeline.briefing_facts(p, TODAY)
    assert [r["company"] for r in f["new_leads"]] == ["Nova"]
    # Delta (draft) and Old (lead) are due; dropped Zeta and far-off Nova are not
    assert [(r["company"], r["_days"]) for r in f["deadlines"]] == [("Old", 1), ("Delta", 4)]
    assert [r["company"] for r in f["interviews"]] == ["Gamma"]
    assert [r["company"] for r in f["replies"]] == ["Beta"]
    line = pipeline.briefing_line(p, TODAY)
    assert line == (
        "job hunt: 1 new lead(s) since yesterday (Nova — AI Eng); deadlines ≤7 days: Old — Eng tomorrow, "
        "Delta — Data in 4 days; interviews upcoming: Gamma; replies received: Beta (rejected)"
    )
    assert pipeline.briefing_line(Pipeline(apps=[{"company": "A", "status": "sent"}]), TODAY) is None


def test_weekly_stats_math(tmp_path):
    p = pipeline.load({"jobs": spec(tmp_path)}, REFS)
    s = pipeline.weekly_stats(p, TODAY)
    assert s["sent_this_week"] == ["Eps — ML"]  # Acme was sent 18 days ago
    assert s["replies"] == ["Beta (rejected)", "Gamma (interview)"]
    assert s["interviews"] == ["Gamma"]
    # Beta 25.02 -> 09.03 = 12 days, Gamma 01.03 -> 05.03 = 4 days
    assert s["avg_response_days"] == 8.0
    assert s["follow_ups"] == [{"name": "Acme — Developer", "days": 18}]
    lines = pipeline.weekly_lines(s)
    assert lines[0] == "Sent this week: 1 (Eps — ML)"
    assert "Avg response time: 8 days" in lines
    assert lines[-1] == "Follow up (>14 days, no reply): Acme — Developer (18 d)"
    assert pipeline.weekly_lines(pipeline.weekly_stats(Pipeline(), TODAY)) == []


def test_counts_and_recent_changes(tmp_path):
    p = pipeline.load({"jobs": spec(tmp_path)}, REFS)
    want = {"new": 2, "drafting": 1, "sent": 2, "interview": 1, "offer": 0, "rejected": 1}
    assert pipeline.counts(p) == want
    ch = pipeline.recent_changes(p)
    assert [c["name"].split(" ")[0] for c in ch] == ["Beta", "Eps", "Gamma", "Delta", "Zeta"]
    assert ch[0] == {"date": "09.03.", "name": "Beta — QA", "status": "rejected", "bucket": "rejected"}


async def test_jobs_collector_briefing_and_weekly(tmp_path):
    cfg = RoutinesConfig(exports_facts=REFS)
    c = make_ctx(tmp_path, cfg, registry={"jobs": spec(tmp_path)})
    facts = await collect("briefing", c)
    assert facts["jobs"].startswith("job hunt: 1 new lead(s)")
    weekly = await collect("weekly", c)
    assert "Sent this week: 1 (Eps — ML)" in weekly["jobs"]
    # not configured / no registry: no section
    assert "jobs" not in await collect("briefing", make_ctx(tmp_path, registry={"jobs": spec(tmp_path)}))
    assert "jobs" not in await collect("briefing", make_ctx(tmp_path, cfg))


def test_job_sentence_in_prose_template_and_card():
    now = datetime(2026, 3, 10, 8, 0)
    facts = {"jobs": "job hunt: 1 new lead(s) since yesterday (Nova — AI Eng)"}
    body, prose = split_prose("Morning!\n[JOBS]\nNova posted a fitting AI role.\n[END]")
    assert prose == {"jobs": "Nova posted a fitting AI role."} and body == "Morning!"
    card = build_card("briefing", facts, now, prose=prose)
    assert ("Job hunt", ["Nova posted a fitting AI role."]) in [(s.heading, s.lines) for s in card.sections]
    fallback = build_card("briefing", facts, now)
    sec = next(s for s in fallback.sections if s.heading == "Job hunt")
    assert sec.lines == ["1 new lead(s) since yesterday (Nova — AI Eng)."]
    assert "**Job hunt**\n1 new lead(s)" in render_template("briefing", facts, now)
    weekly = build_card("weekly", {"jobs": ["Sent this week: 2", "Replies: A (rejected)"]}, now)
    assert next(s for s in weekly.sections if s.heading == "Job hunt").lines[1] == "Replies: A (rejected)"


def test_jobs_panel_and_data_only_fingerprint(ctx, tmp_path):  # noqa: F811
    assert panels.jobs(ctx) == {"available": False}
    assert panels.fingerprint(ctx, "jobs") == ""
    ctx.registry["jobs"] = spec(tmp_path)
    ctx.settings.routines.exports_facts = REFS
    d = panels.jobs(ctx)
    assert d["available"] and d["counts"][2] == {"label": "sent", "n": 2} and len(d["changes"]) == 5
    fp = panels.fingerprint(ctx, "jobs")
    assert fp and panels.fingerprint(ctx, "jobs") == fp  # stable without data changes
    tracker = tmp_path / "jobs" / "tracker.csv"
    tracker.write_text(tracker.read_text().replace("interview", "offer"))
    assert panels.fingerprint(ctx, "jobs") != fp
    with TestClient(create_app(ctx)) as client:
        client.get("/login", params={"token": TOKEN}, follow_redirects=False)
        html = client.get("/panel/jobs").text
    assert "offer" in html and "Beta — QA" in html


def test_prep_pack_button_on_invite():
    prep = ItemAction(
        label="Prep pack",
        agent="jobhunt",
        mode="prep",
        filter="kind==invite",
        goal="Build the interview prep pack for {folder}. Follow instructions/prep.md.",
    )
    cal = ItemAction(
        label="Add to calendar",
        filter="kind==invite",
        say="Propose a calendar entry for {company}; also suggest a 60-min prep block the day before.",
    )
    sets = ItemActions(item_filter="type==job_mail", actions=[prep, cal])
    item = {"type": "job_mail", "kind": "invite", "folder": "done/acme", "company": "Acme"}
    assert [a.label for a in available(sets, item)] == ["Prep pack", "Add to calendar"]
    assert available(sets, {**item, "kind": "rejection"}) == []
    assert goal_for(prep, item) == "Build the interview prep pack for done/acme. Follow instructions/prep.md."
    assert (prep.agent, prep.mode) == ("jobhunt", "prep")
    assert button_for(cal, item).action == SAY_PREFIX + (
        "Propose a calendar entry for Acme; also suggest a 60-min prep block the day before."
    )
