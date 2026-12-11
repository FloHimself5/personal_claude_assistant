"""Fact store (memory/store.py), recall/remember tools, topic-based memory_context, tool-search watch."""

from datetime import UTC, datetime, timedelta

import pytest

from personal_claude_assistant.core.interfaces import IncomingMessage, is_admin_only
from personal_claude_assistant.core.prompt import build_memory_context
from personal_claude_assistant.core.router import Router
from personal_claude_assistant.core.tool_search import DEFAULT_CORE_TOOLS
from personal_claude_assistant.core.tool_watch import ToolWatch, search_outcomes
from personal_claude_assistant.memory import topics
from personal_claude_assistant.memory.store import FactStore, has_fts5, parse_file, query_terms
from personal_claude_assistant.tools.memory import recall, remember_fact, update_memory

NOW = datetime(2026, 3, 4, 9, 5, tzinfo=UTC)


def ws(tmp_path):
    w = tmp_path / "ws"
    (w / "memory" / "archive").mkdir(parents=True)
    (w / "memory" / "2026-03-03.md").write_text(
        "# 2026-03-03\n\n- 10:00 booked the dentist for Friday\n"
        "\n## Conversation summary 18:00\n- the user wants to learn Spanish\n"
    )
    (w / "memory" / "archive" / "2025-11-02.md").write_text("- 08:00 car tyres swapped at Garage Nord\n")
    (w / "memory" / "open.md").write_text("# Open follow-ups\n\n- send the tax form\n")
    (w / "memory" / "archive" / "MEMORY-2026-03-01.md").write_text("- backup, not indexed\n")
    (w / "MEMORY.md").write_text("# Memory\n\n## Family\n- brother Leo plays chess\n")
    return w


@pytest.fixture(params=[True, False], ids=["fts5", "like"])
def store(request):
    if request.param and not has_fts5():
        pytest.skip("sqlite3 without FTS5")
    s = FactStore(None, fts=request.param)
    yield s
    s.close()


def test_parse_sources_tiers_and_tags():
    facts = parse_file(
        "memory/2026-03-03.md", "# 2026-03-03\n- 10:00 a b c\n## Conversation summary 1:00\n- sum x\n", "x"
    )
    assert [(f.text, f.source, f.tier, f.date) for f in facts] == [
        ("a b c", "note", "episodic", "2026-03-03"),
        ("sum x", "summary", "episodic", "2026-03-03"),
    ]
    assert parse_file("memory/archive/2025-01-01.md", "- old one", "x")[0].tier == "archive"
    assert parse_file("memory/people.md", "## Family\n- Leo", "2026-01-01")[0].tags == "people family"
    assert parse_file("memory/archive/MEMORY-2026-03-01.md", "- x y z", "x") == []
    assert query_terms("Where does the user's brother play?") == ["broth", "play"]


def test_sync_is_incremental_and_search_finds_everything(tmp_path, store):
    w = ws(tmp_path)
    assert store.sync(w) == 4  # note, archive, open.md, MEMORY.md (backup skipped)
    assert store.sync(w) == 0
    assert store.search("dentist")[0].source == "note"
    assert store.search("Spanish")[0].source == "summary"
    hit = store.search("tyres garage")[0]
    assert (hit.source, hit.tier, hit.date) == ("archive", "archive", "2025-11-02")
    assert store.search("chess")[0].tier == "profile"
    assert store.search("tax form", tier="project")[0].text == "send the tax form"
    assert store.search("tyres", tier="profile") == []
    (w / "memory" / "2026-03-03.md").write_text("- 11:00 bought a bike\n")
    assert store.sync(w) == 1
    assert store.search("dentist") == [] and store.search("bike")
    (w / "memory" / "open.md").unlink()
    store.sync(w)
    assert store.search("tax form") == []


def test_generated_memory_index_is_not_indexed(tmp_path, store):
    w = ws(tmp_path)
    topics.migrate(w, NOW.date())
    store.sync(w)
    hits = store.search("chess")
    assert len(hits) == 1 and "people" in hits[0].tags  # from people.md, not the index


def test_remember_writes_note_and_fact_and_recall_dedupes(tmp_path, store):
    w = ws(tmp_path)
    assert "Saved" in remember_fact(w, store, "parking spot is P3", False, NOW)
    assert "P3" in (w / "memory" / "2026-03-04.md").read_text()
    out = recall(w, store, "parking spot")
    assert out.count("P3") == 1 and "2026-03-04" in out
    assert recall(w, store, "") == "Error: empty query."
    assert "tier must be" in recall(w, store, "x", tier="bogus")
    assert recall(w, store, "zzzz nothing") == "No matching memories."


def test_long_term_after_migration_goes_to_pending_and_update_edits_topics(tmp_path):
    w = ws(tmp_path)
    topics.migrate(w, NOW.date())
    s = FactStore(None)
    remember_fact(w, s, "likes rye bread", True, NOW)
    assert "rye bread" in (w / "memory" / "new-facts.md").read_text()
    assert s.search("rye")[0].source == "remember"
    assert update_memory(w, "plays chess", "plays go") == "Updated memory/profile.md, memory/people.md."
    assert "plays go" in (w / "memory" / "people.md").read_text()
    assert topics.is_generated((w / "MEMORY.md").read_text())


def test_memory_context_uses_profile_open_and_recent_notes(tmp_path):
    w = ws(tmp_path)
    (w / "MEMORY.md").write_text("# Memory\n\n" + "- a long hand-kept fact about many things\n" * 80)
    before = build_memory_context(w, ["MEMORY.md"], NOW.date(), 2)
    assert "hand-kept" in before and "tax form" not in before  # pre-migration: whole MEMORY.md
    topics.migrate(w, NOW.date())
    after = build_memory_context(w, ["MEMORY.md"], NOW.date(), 2)
    assert 'name="memory/profile.md"' in after and "tax form" in after and "dentist" in after
    assert 'name="MEMORY.md"' not in after and len(after) < len(before)
    assert build_memory_context(w, [], NOW.date(), 0) == ""


def test_recall_is_a_core_tool():
    assert "recall" in DEFAULT_CORE_TOOLS


# --- tool-search watch ---------------------------------------------------------------------------------


def test_search_outcomes():
    uses = ["ToolSearch", "mcp__kitchen__stock_add", "mcp__memory__remember", "ToolSearch"]
    assert search_outcomes(uses) == (2, ["stock_add"], 1)
    assert search_outcomes([]) == (0, [], 0)


def test_watch_counts_and_stats(caplog):
    caplog.set_level("INFO")
    w = ToolWatch()
    w.observe("k", ["ToolSearch", "mcp__kitchen__stock_add"], "Done, added.", NOW)
    w.observe("k", ["ToolSearch", "mcp__kitchen__stock_add"], "ok", NOW)
    w.observe("k", ["ToolSearch", "mcp__hue__light_set"], "ok", NOW)
    w.observe("k", ["ToolSearch"], "Hmm", NOW)
    w.observe("k", [], "Das kann ich leider nicht.", NOW)
    w.observe("k", [], "Sorry, I can't do that secret thing.", NOW)
    w.observe("k", ["mcp__memory__recall"], "I can't find it", NOW)  # a tool was used: not counted
    w.observe("k", ["ToolSearch", "mcp__x__old_tool"], "ok", NOW - timedelta(days=9))
    out = w.stats(now=NOW)
    assert out.index("`stock_add` 2×") < out.index("`light_set` 1×") and "old_tool" not in out
    assert "searches without a tool: 1" in out and "can't-replies without tool use: 2" in out
    assert "then_used=stock_add" in caplog.text and "secret" not in caplog.text


class _WatchAgent:
    def __init__(self):
        self.tool_watch = ToolWatch()


async def test_tools_stats_command_is_admin_only():
    router = Router(_WatchAgent(), {}, {})  # type: ignore[arg-type]
    assert is_admin_only(router.commands["tools"])
    msg = IncomingMessage(channel="discord", chat_id="c", user_id="u", text="/tools stats", is_dm=True)
    assert "Tool search, last 7 days" in await router.commands["tools"](msg, "stats")
    assert "Usage" in await router.commands["tools"](msg, "nope")
    router.role = "user"
    assert "tools" in router.hidden_commands()
