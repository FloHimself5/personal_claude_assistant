from datetime import datetime

import pytest
from test_routines import Chan, FakeAgent, make_ctx

from personal_claude_assistant.config import RoutinesConfig
from personal_claude_assistant.routines.collectors import collect
from personal_claude_assistant.routines.memory_upkeep import run_upkeep
from personal_claude_assistant.routines.service import RoutineService
from personal_claude_assistant.routines.store import RoutineStore

NOW = datetime(2026, 3, 30, 3, 30)
OLD_MEM = "# Memory\n\n## Person\n" + "- fact about the user\n" * 20


def ws_with_notes(tmp_path):
    ws = tmp_path / "ws"
    (ws / "memory").mkdir(parents=True)
    (ws / "MEMORY.md").write_text(OLD_MEM)
    (ws / "memory" / "2026-03-29.md").write_text("- 10:00 call the dentist tomorrow\n")
    (ws / "memory" / "2026-03-01.md").write_text("- old note\n")
    (ws / "memory" / "2026-03-30.md").write_text("- today, untouched\n")
    return ws


def answer(mem: str, open_: str = "- call the dentist") -> str:
    return f"[MEMORY]\n{mem}\n[OPEN]\n{open_}\n[END]"


async def test_upkeep_backup_archive_open(tmp_path):
    ws = ws_with_notes(tmp_path)
    for d in range(1, 9):  # 8 old backups: only the newest 7 stay (incl. the new one)
        (ws / "memory" / "archive").mkdir(exist_ok=True)
        (ws / "memory" / "archive" / f"MEMORY-2026-03-0{d}.md").write_text("b")
    new_mem = OLD_MEM.replace("fact about the user", "merged fact", 5)
    agent = FakeAgent(text=answer(new_mem))
    summary = await run_upkeep(ws, NOW, agent, "m", keep_days=14)
    assert "2 notes read" in summary and "1 notes archived" in summary
    assert "2026-03-29" in agent.prompts[0][0] and "today, untouched" not in agent.prompts[0][0]
    assert (ws / "MEMORY.md").read_text().strip() == new_mem.strip()
    arch = ws / "memory" / "archive"
    assert (arch / "MEMORY-2026-03-30.md").read_text() == OLD_MEM
    assert len(list(arch.glob("MEMORY-*.md"))) == 7
    assert (arch / "2026-03-01.md").exists() and not (ws / "memory" / "2026-03-01.md").exists()
    assert (ws / "memory" / "2026-03-29.md").exists() and (ws / "memory" / "2026-03-30.md").exists()
    assert "call the dentist" in (ws / "memory" / "open.md").read_text()


async def test_upkeep_shrink_guard_keeps_old(tmp_path):
    ws = ws_with_notes(tmp_path)
    summary = await run_upkeep(ws, NOW, FakeAgent(text=answer("# Memory\n- x")), None, 14)
    assert "shrink guard" in summary
    assert (ws / "MEMORY.md").read_text() == OLD_MEM
    assert (ws / "memory" / "open.md").exists()


async def test_upkeep_bad_answer_raises_and_changes_nothing(tmp_path):
    ws = ws_with_notes(tmp_path)
    with pytest.raises(ValueError):
        await run_upkeep(ws, NOW, FakeAgent(text="just prose"), None, 14)
    assert (ws / "MEMORY.md").read_text() == OLD_MEM
    assert (ws / "memory" / "2026-03-01.md").exists()


async def test_run_now_posts_nothing_on_success_and_failure_is_reported(tmp_path):
    ws = ws_with_notes(tmp_path)
    cfg = RoutinesConfig(news={"enabled": False})
    chan = Chan()
    ctx = make_ctx(tmp_path, cfg, workspace=ws)
    mk = lambda agent: RoutineService(  # noqa: E731
        cfg, RoutineStore(tmp_path / "r.db"), chan, "MAIN", ctx, agent, now_fn=lambda: NOW
    )
    assert await mk(FakeAgent(text=answer(OLD_MEM))).run_now("memory_upkeep") == "Done."
    assert chan.sent == []
    await mk(FakeAgent(fail=True)).run_now("memory_upkeep")
    assert "Memory upkeep failed" in chan.sent[0][1]


async def test_open_followups_collector(tmp_path):
    ws = ws_with_notes(tmp_path)
    (ws / "memory" / "open.md").write_text("# Open follow-ups\n\n- call the dentist\n")
    ctx = make_ctx(tmp_path, RoutinesConfig(news={"enabled": False}), workspace=ws)
    ctx.extra["messages"] = lambda: ["Anna: pick up the kids at 5"]
    facts = await collect("briefing", ctx)
    assert facts["open_followups"] == ["call the dentist"]
    assert facts["messages"] == ["Anna: pick up the kids at 5"]
