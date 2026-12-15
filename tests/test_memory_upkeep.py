from datetime import datetime

import pytest
from test_routines import Chan, FakeAgent, make_ctx

from personal_claude_assistant.config import RoutinesConfig
from personal_claude_assistant.memory import topics
from personal_claude_assistant.routines.collectors import collect
from personal_claude_assistant.routines.memory_upkeep import run_upkeep
from personal_claude_assistant.routines.service import RoutineService
from personal_claude_assistant.routines.store import RoutineStore

NOW = datetime(2026, 3, 30, 3, 30)
OLD_MEM = (
    "# Memory\n\n## Person\n- the user is a teacher\n- sister Mia lives in Bonn\n"
    "## Places\n- gym is on Lindenstrasse\n## Work\n- project Atlas ships in June\n"
    "## Misc\n- prefers green tea\n- prefers green tea\n"
)


def ws_with_notes(tmp_path):
    ws = tmp_path / "ws"
    (ws / "memory").mkdir(parents=True)
    (ws / "MEMORY.md").write_text(OLD_MEM)
    (ws / "memory" / "2026-03-29.md").write_text("- 10:00 call the dentist tomorrow\n- Mia moved to Köln\n")
    (ws / "memory" / "2026-03-01.md").write_text("- old note\n")
    (ws / "memory" / "2026-03-30.md").write_text("- today, untouched\n")
    return ws


def answer(profile: str = "- teacher", add: str = "", remove: str = "", open_: str = "- call the dentist"):
    return f"[PROFILE]\n{profile}\n[ADD]\n{add}\n[REMOVE]\n{remove}\n[OPEN]\n{open_}\n[END]"


def test_migrate_splits_memory_with_backup(tmp_path):
    ws = ws_with_notes(tmp_path)
    assert topics.migrate(ws, NOW.date()) is True
    assert "sister Mia" in (ws / "memory/people.md").read_text()
    assert "Lindenstrasse" in (ws / "memory/places.md").read_text()
    assert "Atlas" in (ws / "memory/projects.md").read_text()
    assert "green tea" in (ws / "memory/preferences.md").read_text()
    assert (ws / "memory/archive/MEMORY-premigration-2026-03-30.md").read_text() == OLD_MEM
    index = (ws / "MEMORY.md").read_text()
    assert topics.is_generated(index) and "memory/people.md: 2 facts" in index
    assert len((ws / "memory/profile.md").read_text()) < topics.PROFILE_MAX + 50
    assert topics.migrate(ws, NOW.date()) is False  # once only


async def test_upkeep_sends_only_the_diff_and_applies(tmp_path):
    ws = ws_with_notes(tmp_path)
    for d in range(1, 9):  # 8 old backups: only the newest 7 stay (incl. the new one)
        (ws / "memory" / "archive").mkdir(exist_ok=True)
        (ws / "memory" / "archive" / f"MEMORY-2026-03-0{d}.md").write_text("b")
    agent = FakeAgent(
        text=answer(
            add="people: sister Mia lives in Köln\nplaces: new café on Ringstrasse\nbogus: x",
            remove="sister Mia lives in Bonn\ngym is on Lindenstrasse",
        )
    )
    topics.migrate(ws, NOW.date())
    (ws / "memory/profile.md").write_text("# Profile\n\n- the user is a teacher\n")
    summary = await run_upkeep(ws, NOW, agent, "m", keep_days=14)
    prompt = agent.prompts[0][0]
    assert "2 new notes (model call)" in summary and "1 notes archived" in summary
    assert "Mia moved to Köln" in prompt and "today, untouched" not in prompt
    assert "sister Mia lives in Bonn" in prompt  # touched fact found locally
    assert "Atlas" not in prompt and "green tea" not in prompt  # untouched facts stay local
    people = (ws / "memory/people.md").read_text()
    assert "lives in Köln" in people and "lives in Bonn" not in people
    places = (ws / "memory/places.md").read_text()
    assert "Ringstrasse" in places and "Lindenstrasse" in places  # not touched: never removed
    assert (ws / "memory/preferences.md").read_text().count("green tea") == 1  # deduped
    assert (ws / "memory/profile.md").read_text() == "# Profile\n\n- teacher\n"
    arch = ws / "memory" / "archive"
    assert len(list(arch.glob("MEMORY-????-??-??.md"))) == 7
    assert (arch / "2026-03-01.md").exists() and not (ws / "memory" / "2026-03-01.md").exists()
    assert "call the dentist" in (ws / "memory" / "open.md").read_text()
    assert "memory/open.md: 1 open items" in (ws / "MEMORY.md").read_text()
    again = await run_upkeep(ws, NOW, agent, "m", keep_days=14)  # nothing new: no model call
    assert len(agent.prompts) == 1 and "0 new notes (no model call)" in again


async def test_remembered_facts_are_folded_in_and_cleared(tmp_path):
    ws = ws_with_notes(tmp_path)
    assert "migrated" in await run_upkeep(ws, NOW, FakeAgent(text=answer()), None, 14)
    (ws / "memory/new-facts.md").write_text("# New facts\n\n- allergic to cats\n")
    agent = FakeAgent(text=answer(add="preferences: allergic to cats"))
    await run_upkeep(ws, NOW, agent, None, 14)
    assert "allergic to cats" in agent.prompts[0][0] and "Mia moved" not in agent.prompts[0][0]
    assert "allergic to cats" in (ws / "memory/preferences.md").read_text()
    assert not (ws / "memory/new-facts.md").exists()


async def test_profile_is_capped(tmp_path):
    ws = ws_with_notes(tmp_path)
    long = "\n".join(f"- fact number {i} " + "x" * 60 for i in range(60))
    await run_upkeep(ws, NOW, FakeAgent(text=answer(profile=long)), None, 14)
    assert len((ws / "memory/profile.md").read_text()) <= topics.PROFILE_MAX + 20


async def test_upkeep_bad_answer_raises_and_keeps_topics(tmp_path):
    ws = ws_with_notes(tmp_path)
    with pytest.raises(ValueError):
        await run_upkeep(ws, NOW, FakeAgent(text="just prose"), None, 14)
    assert "lives in Bonn" in (ws / "memory/people.md").read_text()
    assert (ws / "memory" / "2026-03-01.md").exists()
    agent = FakeAgent(text=answer())
    await run_upkeep(ws, NOW, agent, None, 14)  # the retry sends the same diff
    assert "Mia moved to Köln" in agent.prompts[0][0]


async def test_run_now_posts_nothing_on_success_and_failure_is_reported(tmp_path):
    ws = ws_with_notes(tmp_path)
    cfg = RoutinesConfig(news={"enabled": False})
    chan = Chan()
    ctx = make_ctx(tmp_path, cfg, workspace=ws)
    mk = lambda agent: RoutineService(  # noqa: E731
        cfg, RoutineStore(tmp_path / "r.db"), chan, "MAIN", ctx, agent, now_fn=lambda: NOW
    )
    assert await mk(FakeAgent(text=answer())).run_now("memory_upkeep") == "Done."
    assert chan.sent == []
    (ws / "memory" / "2026-03-28.md").write_text("- something new\n")
    await mk(FakeAgent(fail=True)).run_now("memory_upkeep")
    assert "Memory upkeep failed" in chan.sent[0][1]

    class Leaky(FakeAgent):
        async def oneshot(self, prompt, **kw):
            raise OSError("cannot read /Users/" + "erika/ws/memory/people.md, token=abc123def")

    await mk(Leaky()).run_now("memory_upkeep")
    note = chan.sent[-1][1]  # the note in chat names neither the account nor a secret
    assert "OSError: cannot read ~/ws/memory/people.md" in note and "abc123def" not in note


async def test_open_followups_collector(tmp_path):
    ws = ws_with_notes(tmp_path)
    (ws / "memory" / "open.md").write_text("# Open follow-ups\n\n- call the dentist\n")
    ctx = make_ctx(tmp_path, RoutinesConfig(news={"enabled": False}), workspace=ws)
    ctx.extra["messages"] = lambda: ["Anna: pick up the kids at 5"]
    facts = await collect("briefing", ctx)
    assert facts["open_followups"] == ["call the dentist"]
    assert facts["messages"] == ["Anna: pick up the kids at 5"]
