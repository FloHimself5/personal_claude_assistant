"""Nightly memory upkeep: one model call merges daily notes into MEMORY.md and lists open follow-ups.

The model only returns text; this module does all file work inside the workspace (backup first,
shrink guard, archive, never delete notes)."""

from __future__ import annotations

import logging
import re
import shutil
from datetime import date, datetime
from pathlib import Path

from .compose import OneShot

log = logging.getLogger(__name__)

KEEP_BACKUPS = 7
MIN_RATIO = 0.4
MAX_NOTES_CHARS = 60_000
_NOTE = re.compile(r"(\d{4}-\d{2}-\d{2})\.md$")
_SECTIONS = re.compile(r"^\[(MEMORY|OPEN|END)\][ \t]*$", re.M)

PROMPT = (
    "Memory upkeep for a personal assistant. Today is {today}. Below are the long-term memory file "
    "(MEMORY.md), the current open follow-ups and the daily notes of earlier days.\n"
    "1. Rewrite MEMORY.md: merge lasting facts from the notes, remove duplicates, update outdated "
    "entries, keep it short, grouped under headings, one fact per bullet. Never drop facts that are "
    "still true; drop one-off events.\n"
    "2. List the follow-ups that are still open (promised, planned, waiting for someone), one bullet "
    "each, with a date when known; omit what the notes show as done.\n"
    "Answer in exactly this format, nothing else:\n"
    "[MEMORY]\n<full new MEMORY.md>\n[OPEN]\n<bullets>\n[END]\n\n"
    "=== MEMORY.md ===\n{memory}\n=== open follow-ups ===\n{open}\n=== daily notes ===\n{notes}\n"
)


def _notes(mem: Path, today: date) -> list[tuple[date, Path]]:
    out = []
    for p in sorted(mem.glob("*.md")):
        m = _NOTE.fullmatch(p.name)
        if m and (d := date.fromisoformat(m.group(1))) < today:
            out.append((d, p))
    return out


def parse_answer(text: str) -> tuple[str, str]:
    """-> (new MEMORY.md, open follow-ups); ValueError when the markers are missing."""
    marks = list(_SECTIONS.finditer(text))
    names = [m.group(1) for m in marks]
    if names[:2] != ["MEMORY", "OPEN"]:
        raise ValueError("model answer without [MEMORY]/[OPEN] sections")
    parts = {
        m.group(1): text[m.end() : marks[i + 1].start() if i + 1 < len(marks) else len(text)].strip()
        for i, m in enumerate(marks)
    }
    return parts["MEMORY"], parts["OPEN"]


def _backup(ws: Path, mem: Path, today: date) -> None:
    src = ws / "MEMORY.md"
    if not src.exists():
        return
    arch = mem / "archive"
    arch.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, arch / f"MEMORY-{today.isoformat()}.md")
    for old in sorted(arch.glob("MEMORY-????-??-??.md"))[:-KEEP_BACKUPS]:
        old.unlink()


async def run_upkeep(ws: Path, now: datetime, agent: OneShot, model: str | None, keep_days: int) -> str:
    """Returns the one-line summary; raises on failure (the caller posts it)."""
    today = now.date()
    mem = ws / "memory"
    notes = _notes(mem, today) if mem.is_dir() else []
    mem_file, open_file = ws / "MEMORY.md", mem / "open.md"
    if not notes:
        return "memory upkeep: no earlier daily notes, nothing to do"
    old = mem_file.read_text(encoding="utf-8") if mem_file.exists() else ""
    old_open = open_file.read_text(encoding="utf-8") if open_file.exists() else ""
    blob = "\n\n".join(f"## {d.isoformat()}\n{p.read_text(encoding='utf-8')}" for d, p in notes)
    prompt = PROMPT.format(
        today=today.isoformat(),
        memory=old or "(empty)",
        open=old_open or "(none)",
        notes=blob[-MAX_NOTES_CHARS:],
    )
    answer = await agent.oneshot(prompt, source="routine", ref="memory_upkeep", model=model, minimal=True)
    if not answer:
        raise RuntimeError("no answer from the model")
    new, open_text = parse_answer(answer)
    _backup(ws, mem, today)
    kept = True
    if not new or (old and len(new) < MIN_RATIO * len(old)):
        log.warning(
            "memory upkeep: new MEMORY.md too small (%d vs %d chars); kept the old one", len(new), len(old)
        )
        kept = False
    else:
        mem_file.write_text(new.rstrip() + "\n", encoding="utf-8")
    if open_text and open_text.strip().lower() not in ("none", "(none)", "-"):
        open_file.write_text("# Open follow-ups\n\n" + open_text.strip() + "\n", encoding="utf-8")
    else:
        open_file.unlink(missing_ok=True)
    arch = mem / "archive"
    moved = 0
    for d, p in notes:
        if (today - d).days > keep_days:
            arch.mkdir(parents=True, exist_ok=True)
            shutil.move(str(p), arch / p.name)
            moved += 1
    return (
        f"memory upkeep: {len(notes)} notes read, "
        f"MEMORY.md {len(old)}->{len(new) if kept else len(old)} chars"
        f"{'' if kept else ' (kept old: shrink guard)'}, {moved} notes archived"
    )
