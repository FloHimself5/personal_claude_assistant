from datetime import UTC, datetime

from personal_claude_assistant.tools.memory import (
    append_daily,
    append_daily_summary,
    append_long_term,
    create_memory_server,
    read_daily,
    update_memory,
)

NOW = datetime(2026, 3, 4, 9, 5, tzinfo=UTC)


def test_long_term_creates_and_appends(tmp_path):
    append_long_term(tmp_path, "likes tea")
    append_long_term(tmp_path, "a\nb")
    assert (tmp_path / "MEMORY.md").read_text() == "# Memory\n\n- likes tea\n- a b\n"


def test_text_limit(tmp_path):
    append_long_term(tmp_path, "x" * 5000)
    assert len((tmp_path / "MEMORY.md").read_text().splitlines()[-1]) == 2 + 2000


def test_daily(tmp_path):
    append_daily(tmp_path, "met Bob", NOW)
    assert (tmp_path / "memory/2026-03-04.md").read_text() == "# 2026-03-04\n\n- 09:05 met Bob\n"
    assert "met Bob" in read_daily(tmp_path, "2026-03-04")


def test_summary(tmp_path):
    append_daily(tmp_path, "x", NOW)
    append_daily_summary(tmp_path, " sum \n", NOW)
    text = (tmp_path / "memory/2026-03-04.md").read_text()
    assert text.endswith("\n## Conversation summary 09:05\nsum\n")


def test_update_memory(tmp_path):
    append_long_term(tmp_path, "likes tea")
    append_long_term(tmp_path, "lives in X")
    assert "Error" in update_memory(tmp_path, "nope", "y")
    assert "Error" in update_memory(tmp_path, "li", "y")
    update_memory(tmp_path, "tea", "coffee")
    assert "- likes coffee" in (tmp_path / "MEMORY.md").read_text()
    update_memory(tmp_path, "lives in X", "")
    assert (tmp_path / "MEMORY.md").read_text() == "# Memory\n\n- likes coffee\n"


def test_update_missing_file(tmp_path):
    assert "Error" in update_memory(tmp_path, "a", "b")
    assert not (tmp_path / "MEMORY.md").exists()


def test_read_daily_validation(tmp_path):
    assert read_daily(tmp_path, "2026-01-01") == "No notes for 2026-01-01."
    assert "Error" in read_daily(tmp_path, "../MEMORY")


def test_read_daily_gives_a_long_day_in_parts(tmp_path):
    from personal_claude_assistant.tools.memory import NOTES_MAX_CHARS

    lines = [f"- 10:00 entry {i} " + "x" * 80 for i in range(400)]
    full = "# 2026-03-04\n\n" + "\n".join(lines) + "\n"
    (tmp_path / "memory").mkdir()
    (tmp_path / "memory" / "2026-03-04.md").write_text(full, encoding="utf-8")
    seen, offset = "", 0
    for _ in range(10):
        part = read_daily(tmp_path, "2026-03-04", offset)
        body, _, note = part.partition("[cut: ")
        assert len(body) <= NOTES_MAX_CHARS
        seen += body
        if not note:
            break
        assert body.endswith("\n") and f"{len(full)} characters" in note  # whole lines only
        offset = int(note.rsplit("offset=", 1)[1].rstrip("]"))
    assert seen == full and offset > 0
    assert read_daily(tmp_path, "2026-03-04", len(full) + 5) == ""
    short = "# 2026-03-05\n\n- 09:00 one\n"
    (tmp_path / "memory" / "2026-03-05.md").write_text(short, encoding="utf-8")
    assert read_daily(tmp_path, "2026-03-05") == read_daily(tmp_path, "2026-03-05", -3) == short


def test_server_tool_names(tmp_path):
    _, names = create_memory_server(tmp_path)
    assert len(names) == 4 and "mcp__memory__recall" in names
    assert all(n.startswith("mcp__memory__") for n in names)
