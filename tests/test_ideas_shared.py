"""Ideas inbox on the shared share point: path resolver, one-time merge, two authors, share command."""

import threading
from datetime import datetime
from pathlib import Path

import pytest

from personal_claude_assistant.ideas.digest import weekly_digest
from personal_claude_assistant.ideas.store import (
    HEADER,
    IdeasStore,
    merge_legacy,
    resolve_ideas_path,
)
from personal_claude_assistant.instances.share import merge_lines

NOW = datetime(2026, 12, 11, 14, 3)


def clock():
    return NOW


def line(ts, text, by=""):
    b = f"; by: {by}" if by else ""
    return f"- {ts} — {text} (tags: general; from: chat{b})"


def shared_ws(tmp_path, name="alex"):
    shared = tmp_path / "shared" / "ideas" / "ideas.md"
    shared.parent.mkdir(parents=True, exist_ok=True)
    ws = tmp_path / name / "workspace"
    (ws / "plans").mkdir(parents=True)
    (ws / "plans" / "ideas.md").symlink_to(shared)
    return ws, shared


def test_resolver_shared_vs_unshared(tmp_path):
    ws, shared = shared_ws(tmp_path)
    shared.write_text(HEADER)
    assert resolve_ideas_path(ws) == shared.resolve()
    plain = tmp_path / "plain"
    assert resolve_ideas_path(plain) == plain / "ideas.md"
    (plain / "plans").mkdir(parents=True)
    (plain / "plans" / "ideas.md").write_text("regular file, not a share point")
    assert resolve_ideas_path(plain) == plain / "ideas.md"


def test_unshared_store_unchanged(tmp_path):
    s = IdeasStore(tmp_path, clock=clock, by="Alex")
    s.add("a")
    assert s.path == tmp_path / "ideas.md" and s.count() == 1
    assert not list(tmp_path.glob("*.pre-share*"))


def test_merge_on_start_dedupes_renames_and_is_idempotent(tmp_path):
    ws, shared = shared_ws(tmp_path)
    old = "- 2026-12-01 09:00 — old shared note"
    dup = line("2026-12-05 10:00", "dup", "Alex")
    shared.write_text(HEADER + old + "\n" + dup + "\n" + line("2026-12-09 10:00", "late", "Sam") + "\n")
    (ws / "ideas.md").write_text(
        HEADER
        + line("2026-12-03 08:00", "early", "Alex")
        + "\n"
        + dup
        + "\n"
        + line("2026-12-10 08:00", "new", "Alex")
        + "\n"
    )
    store = IdeasStore(ws, clock=clock, by="Alex")
    assert store.path == shared.resolve()
    lines = shared.read_text().splitlines()
    texts = [ln.split(" — ")[1].split(" (")[0] for ln in lines if ln.startswith("- ")]
    assert texts == ["old shared note", "early", "dup", "late", "new"]  # by timestamp, dup once
    assert not (ws / "ideas.md").exists()
    assert (ws / "ideas.md.pre-share-20261211").exists()
    before = shared.read_text()
    IdeasStore(ws, clock=clock, by="Alex")
    assert shared.read_text() == before


def test_concurrent_starts_neither_lose_nor_duplicate(tmp_path):
    shared = tmp_path / "shared" / "ideas.md"
    shared.parent.mkdir()
    shared.write_text(HEADER)
    legacy = tmp_path / "ideas.md"
    rows = "".join(line(f"2026-12-01 10:{i:02d}", f"n{i}", "Alex") + "\n" for i in range(20))
    legacy.write_text(HEADER + rows)
    res: list[int] = []
    ts = [
        threading.Thread(target=lambda: res.append(merge_legacy(shared, legacy, "20261211")))
        for _ in range(6)
    ]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert sorted(res) == [0] * 5 + [20]
    assert len([ln for ln in shared.read_text().splitlines() if ln.startswith("- ")]) == 20
    assert not legacy.exists() and Path(f"{legacy}.pre-share-20261211").exists()


def test_a_start_that_renames_first_does_not_crash_the_other(tmp_path, monkeypatch):
    from personal_claude_assistant.ideas import store as mod

    shared, legacy = tmp_path / "shared" / "ideas.md", tmp_path / "ideas.md"
    legacy.write_text(HEADER + line("2026-12-01 10:00", "n", "Alex") + "\n")
    write = mod._replace

    def slow(fh, path, lines):
        write(fh, path, lines)
        legacy.rename(tmp_path / "ideas.md.pre-share-20261211")  # the other start, right after the new file

    monkeypatch.setattr(mod, "_replace", slow)
    assert merge_legacy(shared, legacy, "20261211") == 1
    assert shared.read_text().count("- 2026-12-01") == 1


def test_two_instances_one_file_and_digest(tmp_path):
    ws_a, shared = shared_ws(tmp_path, "alex")
    ws_b = tmp_path / "sam" / "workspace"
    (ws_b / "plans").mkdir(parents=True)
    (ws_b / "plans" / "ideas.md").symlink_to(shared)
    a = IdeasStore(ws_a, clock=clock, by="Alex")
    b = IdeasStore(ws_b, clock=clock, by="Sam")
    a.add("mine")
    b.add("kettle", "annoyance", "app")
    b.add("lamps")
    assert not (ws_a / "ideas.md").exists() and not (ws_b / "ideas.md").exists()
    assert {i.by for i in a.all()} == {"Alex", "Sam"} and b.count() == 3
    assert weekly_digest(a.all(), "Alex", NOW) == "New notes this week: Sam 2 (1 annoyance), you 1"


def test_a_full_disk_loses_no_idea(tmp_path, monkeypatch):
    """Delete and merge used to empty the file before writing it again."""
    ws, shared = shared_ws(tmp_path)
    s = IdeasStore(ws, clock=clock, by="Alex")
    gone = s.add("a")
    s.add("b")
    before = shared.read_text(encoding="utf-8")
    legacy = tmp_path / "ideas.md"
    legacy.write_text(HEADER + line("2026-12-03 08:00", "early") + "\n", encoding="utf-8")

    def full(*_):
        raise OSError(28, "No space left on device")

    plan = tmp_path / "plan.md"
    plan.write_text("- mine\n", encoding="utf-8")
    with monkeypatch.context() as m:
        m.setattr(Path, "write_text", lambda p, *a, **k: (p.open("w").close(), full()))  # as the real one
        m.setattr("os.fsync", full)
        m.setattr("os.write", full)
        with pytest.raises(OSError, match="No space"):
            s.delete(gone.id)
        assert shared.read_text(encoding="utf-8") == before
        with pytest.raises(OSError, match="No space"):
            merge_legacy(shared, legacy, "20261211")
        assert shared.read_text(encoding="utf-8") == before and legacy.exists()
        with pytest.raises(OSError, match="No space"):
            merge_lines(plan, legacy)
        assert plan.read_text(encoding="utf-8") == "- mine\n"
    assert s.delete(gone.id) and [i.text for i in s.all()] == ["b"]
    assert merge_legacy(shared, legacy, "20261211") == 1 and s.count() == 2
    assert (ws / "plans" / "ideas.md").is_symlink()
    assert [p.name for p in shared.parent.iterdir()] == ["ideas.md"]


def test_add_waiting_for_a_delete_lands_in_the_new_file(tmp_path):
    """The delete replaces the file: whoever waited for the lock must not write to the old one."""
    s = IdeasStore(tmp_path, clock=clock)
    ids = [s.add(f"old {i}").id for i in range(15)]
    adds = [threading.Thread(target=s.add, args=(f"new {i}",)) for i in range(15)]
    dels = [threading.Thread(target=s.delete, args=(i,)) for i in ids]
    for t in [t for pair in zip(adds, dels, strict=True) for t in pair]:
        t.start()
    for t in adds + dels:
        t.join()
    assert sorted(i.text for i in s.all()) == sorted(f"new {i}" for i in range(15))
