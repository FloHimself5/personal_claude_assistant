"""Hand-kept text files survive a write that fails halfway (full disk, text that cannot be encoded)."""

from __future__ import annotations

import os

import pytest

from personal_claude_assistant.memory import topics
from personal_claude_assistant.tools.memory import update_memory
from personal_claude_assistant.util import atomic

BAD = "caf\ud83d"
"""Half an emoji, as JSON may bring it: it cannot be written as UTF-8."""


def test_a_failed_write_keeps_the_old_content(tmp_path, monkeypatch):
    p = tmp_path / "notes.md"
    p.write_text("old\n", encoding="utf-8")
    p.chmod(0o640)
    link = tmp_path / "link.md"
    link.symlink_to(p)
    with pytest.raises(UnicodeEncodeError):
        atomic.write_text(p, BAD)

    def full(fd):
        raise OSError(28, "No space left on device")

    with monkeypatch.context() as m:
        m.setattr(os, "fsync", full)
        with pytest.raises(OSError):
            atomic.write_text(p, "new")
    assert p.read_text(encoding="utf-8") == "old\n" and len(list(tmp_path.iterdir())) == 2
    atomic.write_text(link, "new\n")
    assert link.is_symlink() and p.read_text(encoding="utf-8") == "new\n"
    if os.name == "posix":
        assert p.stat().st_mode & 0o777 == 0o640


def test_memory_file_is_not_emptied_by_a_failed_edit(tmp_path):
    f = tmp_path / topics.MEMORY_FILE
    f.write_text("# Memory\n\n- likes tea\n- has a bike\n", encoding="utf-8")
    with pytest.raises(UnicodeEncodeError):
        update_memory(tmp_path, "likes tea", f"likes {BAD}")
    with pytest.raises(UnicodeEncodeError):
        topics.append_facts(f, "Memory", [BAD])
    assert topics.bullets(topics.read(f)) == ["likes tea", "has a bike"]
