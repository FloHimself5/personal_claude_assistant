"""The ideas inbox: one human-readable file, ``<instance workspace>/ideas.md``, newest at the bottom.

    - 2026-12-11 14:03 — smart plugs for the lamps (tags: app; from: chat)

Writes take an exclusive lock on the file itself (no side files), so nothing but ``ideas.md`` is ever
created or changed. The developer session reads the file later; Jarvis never touches any other plan file."""

from __future__ import annotations

import hashlib
import os
import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from ..util.filelock import try_lock, unlock

FILE_NAME = "ideas.md"
HEADER = (
    "# Ideas inbox\n\n"
    "Ideas and wishes for Jarvis or the app, one per line, newest at the bottom.\n"
    "Format: `- YYYY-MM-DD HH:MM — idea (tags: ...; from: chat|voice|app; by: Name)`\n\n"
)
MAX_TEXT = 1000
SOURCES = ("chat", "voice", "app")
LINE_RX = re.compile(
    r"^- (?P<ts>\d{4}-\d{2}-\d{2} \d{2}:\d{2}) — (?P<text>.*?)"
    r"(?: \(tags: (?P<tags>[^;)]*); from: (?P<src>[^;)]*)(?:; by: (?P<by>[^;)]*))?\))?$"
)
_TAG_RX = re.compile(r"[^\w-]+", re.UNICODE)


@dataclass
class Idea:
    ts: str  # "YYYY-MM-DD HH:MM"
    text: str
    tags: list[str]
    source: str
    by: str = ""  # display name of the author; "" = unknown (legacy line)

    def line(self) -> str:
        by = f"; by: {self.by}" if self.by else ""
        return (
            f"- {self.ts} — {self.text} (tags: {', '.join(self.tags) or 'general'}; from: {self.source}{by})"
        )

    @property
    def id(self) -> str:
        """Short stable id (hash of the timestamp and text) for the app's delete."""
        return hashlib.sha1(f"{self.ts}|{self.text}".encode()).hexdigest()[:8]

    def as_dict(self) -> dict[str, object]:
        return {
            "id": self.id,
            "ts": self.ts,
            "text": self.text,
            "tags": self.tags,
            "source": self.source,
            "by": self.by,
        }


def clean_text(text: str) -> str:
    return " ".join(text.split())[:MAX_TEXT]


def clean_by(by: str) -> str:
    return " ".join(re.sub(r"[;()]", " ", by).split())[:40]


def clean_tags(tag: str) -> list[str]:
    out: list[str] = []
    for part in re.split(r"[,\s]+", tag.lower()):
        t = _TAG_RX.sub("", part.lstrip("#"))[:30]
        if t and t not in out:
            out.append(t)
    return out


def parse_line(line: str) -> Idea | None:
    m = LINE_RX.match(line.strip())
    if m is None:
        return None
    tags = [t.strip() for t in (m["tags"] or "").split(",") if t.strip()]
    return Idea(m["ts"], m["text"], tags, (m["src"] or "chat").strip(), (m["by"] or "").strip())


def read_ideas(path: Path) -> list[Idea]:
    """All ideas in the file, oldest first; [] when it is missing or unreadable (read-only)."""
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return []
    return [i for line in text.splitlines() if (i := parse_line(line)) is not None]


class IdeasStore:
    def __init__(
        self, workspace: Path | str, clock: Callable[[], datetime] = datetime.now, by: str = ""
    ) -> None:
        self.path = Path(workspace) / FILE_NAME
        self.clock = clock
        self.by = clean_by(by)

    def add(self, text: str, tag: str = "", source: str = "chat", by: str = "") -> Idea:
        text = clean_text(text)
        if not text:
            raise ValueError("empty idea")
        idea = Idea(
            f"{self.clock():%Y-%m-%d %H:%M}",
            text,
            clean_tags(tag),
            source if source in SOURCES else "chat",
            clean_by(by) or self.by,
        )
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(self.path, os.O_RDWR | os.O_CREAT, 0o600)
        try:
            self._lock(fd)
            try:
                size = os.fstat(fd).st_size
                prefix = ""
                if size == 0:
                    prefix = HEADER
                else:
                    os.lseek(fd, size - 1, os.SEEK_SET)
                    if os.read(fd, 1) != b"\n":
                        prefix = "\n"
                os.lseek(fd, 0, os.SEEK_END)
                os.write(fd, (prefix + idea.line() + "\n").encode("utf-8"))
                os.fsync(fd)
            finally:
                unlock(fd)
        finally:
            os.close(fd)
        return idea

    def delete(self, idea_id: str) -> bool:
        """Remove the idea with this id; False when none matches. Rewrites ``ideas.md`` in place."""
        if not self.path.exists():
            return False
        fd = os.open(self.path, os.O_RDWR, 0o600)
        try:
            self._lock(fd)
            try:
                with os.fdopen(os.dup(fd), "r", encoding="utf-8", closefd=True) as fh:
                    lines = fh.read().splitlines()
                keep = [ln for ln in lines if not ((i := parse_line(ln)) is not None and i.id == idea_id)]
                if len(keep) == len(lines):
                    return False
                os.ftruncate(fd, 0)
                os.lseek(fd, 0, os.SEEK_SET)
                os.write(fd, ("\n".join(keep) + "\n").encode("utf-8"))
                os.fsync(fd)
                return True
            finally:
                unlock(fd)
        finally:
            os.close(fd)

    @staticmethod
    def _lock(fd: int, wait: float = 3.0) -> None:
        end = time.monotonic() + wait
        while not try_lock(fd):
            if time.monotonic() > end:
                raise TimeoutError("ideas.md is busy")
            time.sleep(0.02)

    def all(self) -> list[Idea]:
        return read_ideas(self.path)

    def recent(self, n: int = 10) -> list[Idea]:
        """The last ``n`` ideas, newest first."""
        return list(reversed(self.all()[-max(1, n) :]))

    def search(self, query: str, n: int = 10) -> list[Idea]:
        words = query.lower().split()
        hits = [
            i for i in self.all() if all(w in f"{i.text} {' '.join(i.tags)} {i.by}".lower() for w in words)
        ]
        return list(reversed(hits[-max(1, n) :]))

    def count(self) -> int:
        return len(self.all())


def show_line(i: Idea) -> str:
    """Display line: the date, then `[Name]` when the author is known."""
    by = f" [{i.by}]" if i.by else ""
    return f"- {i.ts}{by} — {i.text} (tags: {', '.join(i.tags) or 'general'}; from: {i.source})"


def format_ideas(ideas: list[Idea], empty: str = "No ideas saved yet.") -> str:
    return "\n".join(show_line(i) for i in ideas) or empty
