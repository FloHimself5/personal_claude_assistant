"""Nightly memory upkeep: topic files, a short profile, open follow-ups, the archive and the fact index.

Deterministic work runs locally: the one-time split of MEMORY.md into topic files (memory/topics.py, backup
first), dedupe, archiving old notes, regenerating the MEMORY.md index and reindexing the fact store. Only the
condensing uses one model call, and it gets only the diff: daily notes not seen before, facts saved with
`remember` since, and the topic facts those touch (found locally in the fact store) -- never all of memory.
The model only returns text; this module does all file work (never deletes notes)."""

from __future__ import annotations

import hashlib
import json
import logging
import re
import shutil
from datetime import date, datetime
from pathlib import Path

from ..memory import topics
from ..memory.store import FactStore, default_db
from .compose import OneShot

log = logging.getLogger(__name__)

KEEP_BACKUPS = 7
MAX_NOTES_CHARS = 60_000
TOUCHED_PER_NOTE = 3
MAX_TOUCHED = 60
STATE_FILE = ".upkeep.json"
_NOTE = re.compile(r"(\d{4}-\d{2}-\d{2})\.md$")
_SECTIONS = re.compile(r"^\[(PROFILE|ADD|REMOVE|OPEN|END)\][ \t]*$", re.M)
_ADD = re.compile(r"^\s*[-*]?\s*(people|places|preferences|projects)\s*:\s*(.+\S)\s*$", re.I)

PROMPT = (
    "Memory upkeep for a personal assistant. Today is {today}. Long-term memory is split into topic files "
    "(people, places, preferences, projects) and a short profile. Below: the current profile, the existing "
    "facts these notes touch, the open follow-ups, and only the NEW notes since the last upkeep.\n"
    "1. [PROFILE]: rewrite the profile: the most useful lasting facts about the user, one per bullet, "
    "at most {limit} characters in total.\n"
    "2. [ADD]: lasting facts from the new notes that are not known yet, one per line as `<topic>: <fact>` "
    "(topic = people, places, preferences or projects). Skip one-off events.\n"
    "3. [REMOVE]: touched facts that are now wrong or replaced, copied exactly, one per line.\n"
    "4. [OPEN]: follow-ups still open (promised, planned, waiting for someone), one bullet each with a date "
    "when known; omit what the notes show as done.\n"
    "Answer in exactly this format, nothing else (empty sections are fine):\n"
    "[PROFILE]\n<bullets>\n[ADD]\n<topic: fact lines>\n[REMOVE]\n<facts>\n[OPEN]\n<bullets>\n[END]\n\n"
    "=== profile ===\n{profile}\n=== touched facts ===\n{touched}\n=== open follow-ups ===\n{open}\n"
    "=== new notes ===\n{notes}\n"
)


def _notes(mem: Path, today: date) -> list[tuple[date, Path]]:
    out = []
    for p in sorted(mem.glob("*.md")):
        m = _NOTE.fullmatch(p.name)
        if m and (d := date.fromisoformat(m.group(1))) < today:
            out.append((d, p))
    return out


def parse_answer(text: str) -> dict[str, str]:
    """-> {PROFILE, ADD, REMOVE, OPEN: text}; ValueError when the markers are missing."""
    marks = list(_SECTIONS.finditer(text))
    names = [m.group(1) for m in marks]
    if not {"PROFILE", "OPEN"} <= set(names):
        raise ValueError("model answer without [PROFILE]/[OPEN] sections")
    return {
        m.group(1): text[m.end() : marks[i + 1].start() if i + 1 < len(marks) else len(text)].strip()
        for i, m in enumerate(marks)
        if m.group(1) != "END"
    }


def _none(text: str) -> bool:
    return text.strip().lower() in ("", "none", "(none)", "-", "(empty)")


def _digest(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()[:16]


def _load_state(mem: Path) -> dict[str, str]:
    try:
        data = json.loads((mem / STATE_FILE).read_text(encoding="utf-8"))
        return {str(k): str(v) for k, v in (data.get("notes") or {}).items()}
    except (OSError, ValueError, AttributeError):
        return {}


def _save_state(mem: Path, seen: dict[str, str]) -> None:
    (mem / STATE_FILE).write_text(json.dumps({"notes": seen}, indent=1), encoding="utf-8")


def _backup(ws: Path, mem: Path, today: date) -> None:
    """Snapshot profile + topic files (one file per night, newest 7 kept)."""
    parts = [f"## {n}.md\n{topics.read(topics.path(ws, n))}" for n in (topics.PROFILE, *topics.TOPICS)]
    arch = mem / "archive"
    arch.mkdir(parents=True, exist_ok=True)
    (arch / f"MEMORY-{today.isoformat()}.md").write_text("\n".join(parts), encoding="utf-8")
    for old in sorted(arch.glob("MEMORY-????-??-??.md"))[:-KEEP_BACKUPS]:
        old.unlink()


def touched_facts(store: FactStore, texts: list[str]) -> list[str]:
    """Existing topic/profile facts that share keywords with the new notes (local search, no model)."""
    out: list[str] = []
    for t in texts:
        for f in store.search(t, TOUCHED_PER_NOTE, "profile") + store.search(t, 1, "project"):
            if f.source == "upkeep" and f.text not in out:
                out.append(f.text)
        if len(out) >= MAX_TOUCHED:
            break
    return out[:MAX_TOUCHED]


def _apply(ws: Path, parts: dict[str, str], touched: list[str]) -> tuple[int, int, int]:
    """Write the model's answer: profile (capped), added facts, removals (touched facts only).
    Returns (profile chars, added, removed)."""
    profile = parts.get("PROFILE", "")
    p_path = topics.path(ws, topics.PROFILE)
    old_profile = topics.read(p_path)
    if not _none(profile):
        body = topics.cap_profile("\n".join(f"- {b}" for b in topics.bullets(profile)))
        if len(body) < len(profile.strip()) - 5:
            log.info("memory upkeep: profile capped at %d chars", topics.PROFILE_MAX)
        p_path.write_text(f"# {topics.TITLES[topics.PROFILE]}\n\n{body}\n", encoding="utf-8")
    elif not old_profile:
        p_path.write_text(f"# {topics.TITLES[topics.PROFILE]}\n", encoding="utf-8")
    added: dict[str, list[str]] = {t: [] for t in topics.TOPICS}
    for line in parts.get("ADD", "").splitlines():
        if m := _ADD.match(line):
            added[m.group(1).lower()].append(m.group(2))
    n_added = sum(topics.append_facts(topics.path(ws, t), topics.TITLES[t], f) for t, f in added.items())
    allowed = {topics.norm(t) for t in touched}
    drop = {k for line in parts.get("REMOVE", "").splitlines() if (k := topics.norm(line)) in allowed}
    n_removed = sum(topics.remove_facts(topics.path(ws, t), drop) for t in topics.TOPICS)
    return len(topics.read(p_path)), n_added, n_removed


async def run_upkeep(ws: Path, now: datetime, agent: OneShot, model: str | None, keep_days: int) -> str:
    """Returns the one-line summary; raises on failure (the caller posts it). A failed model call leaves
    the topic files and the 'seen notes' state unchanged, so the retry sends the same diff."""
    today = now.date()
    mem = ws / "memory"
    mem.mkdir(parents=True, exist_ok=True)
    migrated = topics.migrate(ws, today)
    store = FactStore(default_db(ws))
    try:
        store.sync(ws)
        notes = _notes(mem, today)
        seen = _load_state(mem)
        fresh = [(d, p) for d, p in notes if seen.get(p.name) != _digest(p)]
        pending_path = topics.path(ws, topics.PENDING)
        pending = topics.read(pending_path)
        new_texts = [b for _, p in fresh for b in topics.bullets(topics.read(p))]
        new_texts += topics.bullets(pending)
        called = False
        stats = (len(topics.read(topics.path(ws, topics.PROFILE))), 0, 0)
        if new_texts:
            touched = touched_facts(store, new_texts)
            blob = "\n\n".join(f"## {d.isoformat()}\n{topics.read(p)}" for d, p in fresh)
            if pending.strip():
                blob += f"\n\n## saved with remember\n{pending}"
            prompt = PROMPT.format(
                today=today.isoformat(),
                limit=topics.PROFILE_MAX,
                profile=topics.read(topics.path(ws, topics.PROFILE)) or "(empty)",
                touched="\n".join(f"- {t}" for t in touched) or "(none)",
                open=topics.read(mem / "open.md") or "(none)",
                notes=blob[-MAX_NOTES_CHARS:],
            )
            answer = await agent.oneshot(
                prompt, source="routine", ref="memory_upkeep", model=model, minimal=True
            )
            if not answer:
                raise RuntimeError("no answer from the model")
            parts = parse_answer(answer)
            _backup(ws, mem, today)
            stats = _apply(ws, parts, touched)
            open_text = parts.get("OPEN", "")
            if not _none(open_text):
                (mem / "open.md").write_text(
                    "# Open follow-ups\n\n" + open_text.strip() + "\n", encoding="utf-8"
                )
            else:
                (mem / "open.md").unlink(missing_ok=True)
            pending_path.unlink(missing_ok=True)
            seen.update({p.name: _digest(p) for _, p in fresh})
            called = True
        deduped = sum(topics.dedupe(topics.path(ws, t)) for t in topics.TOPICS)
        moved = 0
        for d, p in notes:
            if (today - d).days > keep_days:
                (mem / "archive").mkdir(parents=True, exist_ok=True)
                shutil.move(str(p), mem / "archive" / p.name)
                seen.pop(p.name, None)
                moved += 1
        _save_state(mem, seen)
        topics.write_index(ws)
        store.sync(ws)
        n_facts = store.count()
    finally:
        store.close()
    return (
        f"memory upkeep: {'migrated MEMORY.md to topic files, ' if migrated else ''}"
        f"{len(fresh)} new notes{' (model call)' if called else ' (no model call)'}, "
        f"profile {stats[0]} chars, {stats[1]} facts added, {stats[2]} removed, "
        f"{deduped} duplicates dropped, "
        f"{moved} notes archived, {n_facts} facts indexed"
    )
