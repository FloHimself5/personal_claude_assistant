"""The ideas inbox: one human-readable file, ``<instance workspace>/ideas.md``, newest at the bottom.

    - 2026-12-11 14:03 — smart plugs for the lamps (tags: app; from: chat)

Writes take an exclusive lock on the file itself (no lock file). A new idea is appended; delete and merge
replace the file in one step, so that a failed write (full disk) leaves the old one. The developer session
reads the file later; Jarvis never touches any other plan file."""

from __future__ import annotations

import contextlib
import hashlib
import logging
import os
import re
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import BinaryIO

from ..util import atomic
from ..util.filelock import try_lock, unlock

log = logging.getLogger(__name__)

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


def resolve_ideas_path(workspace: Path | str) -> Path:
    """THE ideas file of this workspace: the shared file when ``plans/ideas.md`` is a symlink (the
    ``ideas`` share point), else ``<workspace>/ideas.md``."""
    ws = Path(workspace)
    link = ws / "plans" / FILE_NAME
    if link.is_symlink():
        return link.resolve()
    return ws / FILE_NAME


def _norm(line: str) -> str:
    return " ".join(line.split())


def _lock(fd: int, wait: float = 3.0) -> None:
    end = time.monotonic() + wait
    while not try_lock(fd):
        if time.monotonic() > end:
            raise TimeoutError("ideas.md is busy")
        time.sleep(0.02)


def _is_current(fh: BinaryIO, path: Path) -> bool:
    try:
        return os.path.samestat(os.fstat(fh.fileno()), os.stat(path))
    except FileNotFoundError:
        return False


@contextmanager
def _locked(path: Path) -> Iterator[BinaryIO]:
    """`path` opened (created when missing) and locked. `_replace` puts a new file in its place: whoever
    waited for the lock of the old one opens the new one."""
    while True:
        fh = os.fdopen(os.open(path, os.O_RDWR | os.O_CREAT, 0o600), "r+b", buffering=0)
        try:
            _lock(fh.fileno())
            if _is_current(fh, path):
                yield fh
                return
        finally:
            if not fh.closed:
                unlock(fh.fileno())
                fh.close()


def _replace(fh: BinaryIO, path: Path, lines: list[str]) -> None:
    """New content for the locked file, in one step."""
    if os.name == "nt":  # Windows replaces no open file; the lock is given back a moment early there
        fh.close()
    atomic.write_text(path, "\n".join(lines) + "\n")


def merge_legacy(shared: Path, legacy: Path, today: str = "") -> int:
    """Fold ``legacy`` (a regular per-instance ideas.md) into the ``shared`` file, once.

    Runs under the shared file's exclusive lock and re-checks ``legacy`` inside it, so two instances
    starting together neither lose nor duplicate a line. Lines already there (whitespace-normalised) are
    skipped; parseable lines go in by timestamp, others at the end. ``legacy`` is renamed to
    ``ideas.md.pre-share-<YYYYMMDD>``. Returns the number of lines added."""
    if legacy.is_symlink() or not legacy.is_file():
        return 0
    shared.parent.mkdir(parents=True, exist_ok=True)
    with _locked(shared) as fh:
        if legacy.is_symlink() or not legacy.is_file():  # the other instance was faster
            return 0
        try:
            extra = legacy.read_text(encoding="utf-8").splitlines()
        except OSError:
            return 0
        lines = fh.read().decode("utf-8").splitlines()
        if not lines:
            lines = HEADER.rstrip("\n").split("\n") + [""]
        seen = {_norm(ln) for ln in lines}
        added = 0
        for ln in extra:
            idea = parse_line(ln)
            if not ln.lstrip().startswith("- ") or _norm(ln) in seen:
                continue
            seen.add(_norm(ln))
            at = len(lines)
            for k in range(len(lines) - 1 if idea else -1, -1, -1):
                cur = parse_line(lines[k])
                if cur is not None and idea is not None and cur.ts <= idea.ts:
                    at = k + 1
                    break
                if cur is not None:
                    at = k  # newer than the new one: keep looking further up
            lines.insert(at, ln.rstrip())
            added += 1
        day = today or datetime.now().strftime("%Y%m%d")
        if added:
            _replace(fh, shared, lines)
        # `_replace` put a new file there, whose lock is free: another start may have renamed `legacy` by now
        with contextlib.suppress(FileNotFoundError):
            legacy.replace(legacy.with_name(f"{legacy.name}.pre-share-{day}"))
    log.info("ideas: merged %d line(s) from %s into the shared file", added, legacy.name)
    return added


class IdeasStore:
    def __init__(
        self, workspace: Path | str, clock: Callable[[], datetime] = datetime.now, by: str = ""
    ) -> None:
        self.path = resolve_ideas_path(workspace)
        self.clock = clock
        self.by = clean_by(by)
        legacy = Path(workspace) / FILE_NAME
        if self.path != legacy and legacy.is_file() and not legacy.is_symlink():
            try:
                merge_legacy(self.path, legacy, f"{clock():%Y%m%d}")
            except (OSError, TimeoutError) as e:
                log.warning("ideas: could not merge %s into the shared file: %s", legacy.name, e)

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
        with _locked(self.path) as fh:
            fd = fh.fileno()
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
        return idea

    def delete(self, idea_id: str) -> bool:
        """Remove the idea with this id; False when none matches."""
        if not self.path.exists():
            return False
        with _locked(self.path) as fh:
            lines = fh.read().decode("utf-8").splitlines()
            keep = [ln for ln in lines if not ((i := parse_line(ln)) is not None and i.id == idea_id)]
            if len(keep) == len(lines):
                return False
            _replace(fh, self.path, keep)
            return True

    _lock = staticmethod(_lock)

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
