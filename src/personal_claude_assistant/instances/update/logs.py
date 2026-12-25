"""Reads an instance's daily log: which features came up at a start, the start check, new warnings."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

_LINE = re.compile(r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})[,.]\d+\s+([A-Z]+)\s+(\S+?):\s(.*)$")
_ON = re.compile(r"^feature (\S+) on$")
_OFF = re.compile(r"^feature (\S+?):? (?:unavailable|could not be built): skipped$")
_WAKE = "wake word: listening"
WAKE = "wake word listening"
"""Comes later than its feature's "on" line and is what stops without the `wake` extra."""
_OUTSIDE = "tailscale:"
"""The part of the start check that asks the network and not this version: no reason to go back."""
MAX_LINE = 140


@dataclass
class Start:
    """What the log says about one start."""

    on: set[str] = field(default_factory=set)
    off: set[str] = field(default_factory=set)
    """Tried and not running ("unavailable" or "could not be built")."""
    check_ok: bool = False
    check_failed: str = ""


def files(log_dir: Path) -> list[Path]:
    return sorted(log_dir.glob("assistant-????-??-??.log"))


def _records(text: str) -> list[tuple[str, str, str]]:
    """(time, level, message) of every record; the lines of a traceback are left out."""
    return [(m.group(1), m.group(2), m.group(4)) for line in text.splitlines() if (m := _LINE.match(line))]


def _read(path: Path, offset: int = 0) -> str:
    try:
        with path.open("rb") as f:
            f.seek(offset)
            return f.read().decode("utf-8", errors="replace")
    except OSError:
        return ""


def parse(text: str) -> Start:
    s = Start()
    for _at, _level, msg in _records(text):
        if m := _ON.match(msg):
            s.on.add(m.group(1))
        elif m := _OFF.match(msg):
            s.off.add(m.group(1))
        elif msg.startswith(_WAKE):
            s.on.add(WAKE)
        elif msg.startswith("start check ok"):
            s.check_ok = True
        elif msg.startswith("start check failed: "):
            failed = msg.removeprefix("start check failed: ")
            if all(part.startswith(_OUTSIDE) for part in failed.split("; ")):
                s.check_ok = True  # the warning itself is still shown as new in the log
            else:
                s.check_failed = failed
    return s


def last_start(log_dir: Path) -> tuple[set[str], float]:
    """Features that came up at the newest start in the logs, and when that was (0: no start found).

    Every start names each feature once: going back, a name seen before belongs to an earlier start."""
    on: set[str] = set()
    seen: set[str] = set()
    wake, started = False, 0.0
    for path in reversed(files(log_dir)):
        for at, _level, msg in reversed(_records(_read(path))):
            if msg.startswith(_WAKE):
                wake = True
            up, down = _ON.match(msg), _OFF.match(msg)
            if not (up or down):
                continue
            name = (up or down).group(1)  # type: ignore[union-attr]
            if name in seen:
                return on, started
            if not seen and wake:
                on.add(WAKE)
            seen.add(name)
            started = datetime.strptime(at, "%Y-%m-%d %H:%M:%S").timestamp()
            if up:
                on.add(name)
    return on, started


def last_check(log_dir: Path) -> bool | None:
    """Whether the newest start in the logs passed its start check (None: no start found)."""
    for path in reversed(files(log_dir)):
        for _at, _level, msg in reversed(_records(_read(path))):
            if msg.startswith("start check "):
                return parse(f"2000-01-01 00:00:00,0 INFO x: {msg}").check_ok
            if _ON.match(msg) or _OFF.match(msg):
                return False
    return None


def mark(log_dir: Path) -> dict[str, int]:
    """File sizes now; `since` reads what was written after that."""
    return {p.name: p.stat().st_size for p in files(log_dir)}


def since(log_dir: Path, marks: dict[str, int]) -> str:
    return "".join(_read(p, marks.get(p.name, 0)) for p in files(log_dir) if p.name >= max(marks, default=""))


def _shape(msg: str) -> str:
    """A message without its numbers and quoted values, to recognise it again."""
    return re.sub(r"\d+", "#", re.sub(r"'[^']*'|\"[^\"]*\"", "*", msg))[:120]


def problems(text: str) -> dict[str, str]:
    """shape -> the message, for every warning and error."""
    return {
        _shape(msg): f"{level.lower()}: {msg[:MAX_LINE]}"
        for _at, level, msg in _records(text)
        if level in ("WARNING", "ERROR", "CRITICAL")
    }


def known_problems(log_dir: Path) -> set[str]:
    """Shapes of the warnings and errors in the kept logs: not news after an update."""
    return {shape for p in files(log_dir) for shape in problems(_read(p))}
