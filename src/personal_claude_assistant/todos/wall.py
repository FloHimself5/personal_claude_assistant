"""The to-dos of several people on the household's display, through the share point ``wall``.

Each person's own Jarvis writes one small file, ``<root>/shared/wall/cache/todos-<instance>.json``, with what
its own kiosk would show anyway (`kiosk_view.select`: short titles and due dates, plus how many more) and
nothing else. The household's instance reads those files and never opens anybody's database. The file is
replaced as a whole, so nothing that was done, changed or made private stays in it; its time stamp says when
the person's Jarvis last looked. It lies in a folder called ``cache`` because backups skip those: the lines
are made again within seconds and would otherwise live on in everybody's backup.

Whose file counts is decided by ``instances.yaml`` alone (read while running): the member instances that
belong to a person. Without a household instance among the members nothing is written at all."""

from __future__ import annotations

import json
import logging
import os
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from ..util import atomic
from .kiosk_view import PANEL_MAX, SLIPPED_MAX, select, short_title
from .store import SLIP_DAYS, Todo, parse_due

log = logging.getLogger("assistant")

POINT = "wall"
FOLDER = "cache"
PREFS = "wall_todos.json"
HEARTBEAT_S = 60
OLD_S = 10 * 60
"""Not looked at for this long: the person's Jarvis is down, the lines are marked with their time."""
GONE_S = 6 * 3600
"""And after this long they are left out."""
MAX_FILE = 32_000
MAX_NAME = 24
PALETTE = ("#5b8def", "#e58a3c", "#3fa66b", "#b06fd8", "#d9596c", "#2f9fb0")
INKS = ("#ffffff", "#10151c")
_DUE = re.compile(r"\d{4}-\d{2}-\d{2}( \d{2}:\d{2})?")


def _path(name: str, root: Path) -> Path:
    return root / "shared" / POINT / FOLDER / f"todos-{name}.json"


def forget(name: str, root: Path) -> None:
    """Delete what an instance has published."""
    _path(name, root).unlink(missing_ok=True)


class Members:
    """The people of a share point the household belongs to (``wall``: whose to-dos may be on it), from
    ``instances.yaml`` (parsed again when it changes).
    Not readable: nobody."""

    def __init__(self, root: Path, point: str = POINT) -> None:
        self.root, self.point = root, point
        self._stamp: tuple[int, int] | None = None
        self._people: list[Any] = []
        self._households: set[str] = set()

    def _refresh(self) -> None:
        from ..instances.registry import load, load_shared, registry_path

        try:
            st = registry_path(self.root).stat()
            if (stamp := (st.st_mtime_ns, st.st_size)) == self._stamp:
                return
            names = load_shared(self.root).get(self.point) or []
            members = [i for i in load(self.root) if i.name in names]
        except Exception as e:  # noqa: BLE001 - never more than what the registry says
            log.debug("%s: registry: %s", self.point, type(e).__name__)
            self._stamp, self._people, self._households = None, [], set()
            return
        self._stamp = stamp
        self._people = [i for i in members if not i.household and i.enabled]
        self._households = {i.name for i in members if i.household}

    def people(self) -> list[Any]:
        self._refresh()
        return self._people

    def households(self) -> set[str]:
        self._refresh()
        return self._households


# ---- a person's side -----------------------------------------------------------------------------------


def selection(rows: list[Todo], now: datetime) -> dict[str, Any]:
    """What leaves the person's instance."""
    due, slipped = select(rows, now)
    return {
        "due": [{"text": short_title(t.text), "due": t.due} for t in due[:PANEL_MAX]],
        "due_total": len(due),
        "slipped": [{"text": short_title(t.text), "due": t.due} for t in slipped[:SLIPPED_MAX]],
        "slipped_total": len(slipped),
    }


class Publisher:
    """Keeps this person's file up to date; ``rows`` = their open to-dos."""

    def __init__(self, me: str, root: Path, rows: Callable[[], list[Todo]], prefs: Path) -> None:
        self.me, self.root, self.rows, self.prefs = me, root, rows, prefs
        self.members = Members(root)
        self._last: str | None = None

    @property
    def available(self) -> bool:
        """This person is a member and a household instance reads the wall."""
        return bool(self.members.households()) and self.me in {i.name for i in self.members.people()}

    @property
    def show(self) -> bool:
        """The person's own switch: on until they switch it off (a damaged file counts as off)."""
        try:
            return json.loads(self.prefs.read_text(encoding="utf-8")).get("show") is True
        except FileNotFoundError:
            return True
        except (OSError, ValueError, AttributeError):
            return False

    def set_show(self, on: bool) -> None:
        """Applies at once: off deletes the published lines before this returns."""
        atomic.write_text(self.prefs, json.dumps({"show": bool(on)}))
        self.tick()

    def tick(self, now: datetime | None = None) -> None:
        if not self.show or not self.available:
            forget(self.me, self.root)
            self._last = None
            return
        now = now or datetime.now()
        path = _path(self.me, self.root)
        text = json.dumps(selection(self.rows(), now), ensure_ascii=False)
        try:
            age = now.timestamp() - path.stat().st_mtime
        except OSError:
            age = None
        if text != self._last or age is None:
            path.parent.mkdir(parents=True, exist_ok=True)
            for folder in (path.parent, path.parent.parent):
                folder.chmod(0o700)
            atomic.write_text(path, text)
            self._last = text
        elif not 0 <= age < HEARTBEAT_S:
            os.utime(path)


# ---- the household's side ------------------------------------------------------------------------------


@dataclass(frozen=True)
class Badge:
    """How a person is marked: letters first (never by colour alone), then the person's colour."""

    name: str
    letters: str
    color: str
    ink: str


def _letters(name: str) -> str:
    return "".join(c for c in name if c.isalnum())


def initials(names: list[str]) -> list[str]:
    """One letter each; people with the same one get the first letter that tells them apart as well
    ("Alex", "Alina" -> "Ae", "Ai"), and a number when the names do not differ."""
    clean = [_letters(n) or "?" for n in names]
    out = [c[0].upper() for c in clean]
    for i, c in enumerate(clean):
        same = [o for j, o in enumerate(clean) if j != i and o[0].upper() == c[0].upper()]
        if not same:
            continue
        for k in range(1, len(c)):
            if all(o[k : k + 1].lower() != c[k].lower() for o in same):
                out[i] = c[0].upper() + c[k].lower()
                break
    seen: dict[str, int] = {}
    for i, b in enumerate(out):
        if out.count(b) > 1:
            seen[b] = seen.get(b, 0) + 1
            clean[i] = f"{b[0]}{seen[b]}"
        else:
            clean[i] = b
    return clean


def _rgb(color: str) -> tuple[int, int, int]:
    return int(color[1:3], 16), int(color[3:5], 16), int(color[5:7], 16)


def _luminance(color: str) -> float:
    lin = [
        (c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4) for c in (x / 255 for x in _rgb(color))
    ]
    return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]


def _ink(color: str) -> str:
    def contrast(ink: str) -> float:
        a, b = sorted((_luminance(color), _luminance(ink)))
        return (b + 0.05) / (a + 0.05)

    return INKS[0] if contrast(INKS[0]) >= 3 else INKS[1]  # large bold letters: 3:1 is enough


def badges(people: list[tuple[str, str]]) -> list[Badge]:
    """``[(name, registry colour)]`` -> badges; no colour, or one too close to an earlier person's, gets the
    palette colour farthest from those in use."""
    used: list[str] = []

    def distance(color: str) -> float:
        return min(
            (sum((a - b) ** 2 for a, b in zip(_rgb(color), _rgb(u), strict=True)) for u in used), default=1e9
        )

    for _, color in people:
        if not re.fullmatch(r"#[0-9a-fA-F]{6}", color) or distance(color) < 60**2:
            color = max(PALETTE, key=distance)
        used.append(color.lower())
    names = [n[:MAX_NAME] for n, _ in people]
    return [Badge(n, b, c, _ink(c)) for n, b, c in zip(names, initials(names), used, strict=True)]


def fair(items: list[dict[str, Any]], limit: int) -> list[dict[str, Any]]:
    """At most ``limit`` of ``items`` in their order: first an equal share for everybody (``who``), then the
    rest as it comes. The page does the same for the few lines of its tile (tiles.js ``fairPick``)."""
    if len(items) <= limit:
        return items
    share = limit // len({i["who"] for i in items})
    taken: dict[int, int] = {}
    first = []
    for n, item in enumerate(items):
        if taken.get(item["who"], 0) < share:
            taken[item["who"]] = taken.get(item["who"], 0) + 1
            first.append(n)
    rest = [n for n in range(len(items)) if n not in first][: limit - len(first)]
    return [items[n] for n in sorted([*first, *rest])]


def _lines(raw: Any, limit: int) -> list[dict[str, str]]:
    out = []
    for x in raw[:limit] if isinstance(raw, list) else []:
        text, due = (x.get("text"), x.get("due")) if isinstance(x, dict) else (None, None)
        if (
            not isinstance(text, str)
            or not text.strip()
            or not isinstance(due, str)
            or not _DUE.fullmatch(due)
        ):
            continue
        try:
            parse_due(due)
        except ValueError:
            continue
        out.append({"text": short_title(text), "due": due})
    return out


def _total(raw: Any, least: int) -> int:
    return max(least, min(raw, 999)) if isinstance(raw, int) and not isinstance(raw, bool) else least


def _overdue(due: str, now: datetime) -> bool:
    at = parse_due(due)
    return at < now if " " in due else at.date() < now.date()


class WallReader:
    """What the household's display shows and says: everybody's published lines, merged by due date."""

    def __init__(self, me: str, root: Path) -> None:
        self.me, self.root = me, root
        self.members = Members(root)

    def _read(self, name: str, now: datetime) -> tuple[dict[str, Any], str | None] | None:
        """(the person's lines, "HH:MM" when they are old); None: nothing published, or too old."""
        path = _path(name, self.root)
        try:
            stamp = path.stat()
            if stamp.st_size > MAX_FILE:
                return None
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        age = now.timestamp() - stamp.st_mtime
        if not isinstance(raw, dict) or age > GONE_S:
            return None
        due, slipped = _lines(raw.get("due"), PANEL_MAX), _lines(raw.get("slipped"), SLIPPED_MAX)
        lines = {
            "due": due,
            "due_total": _total(raw.get("due_total"), len(due)),
            "slipped": slipped,
            "slipped_total": _total(raw.get("slipped_total"), len(slipped)),
        }
        return lines, f"{datetime.fromtimestamp(stamp.st_mtime):%H:%M}" if age > OLD_S else None

    def view(self, now: datetime | None = None) -> dict[str, Any]:
        """The kiosk's ``GET /todos`` for a household. As `kiosk_view.kiosk_todos`, plus:

        - ``people`` ``[{name, badge, color, ink, since}]``; empty when the wall has one person,
        - ``who`` on each item and ``slipped_who``: indexes into ``people``,
        - ``more``: due but not listed,
        - ``old`` ``[{name, since}]``: their Jarvis has not answered since then."""
        now = (now or datetime.now()).replace(tzinfo=None)
        people = self.members.people() if self.me in self.members.households() else []
        marks = badges([(i.display_name, i.color) for i in people])
        due: list[dict[str, Any]] = []
        slipped: list[dict[str, Any]] = []
        totals = [0, 0]
        since: dict[int, str] = {}
        for who, inst in enumerate(people):
            if (got := self._read(inst.name, now)) is None:
                continue
            lines, old = got
            if old:
                since[who] = old
            due += [{**x, "who": who, "overdue": _overdue(x["due"], now)} for x in lines["due"]]
            slipped += [{**x, "who": who} for x in lines["slipped"]]
            totals[0] += lines["due_total"]
            totals[1] += lines["slipped_total"]
        due.sort(key=lambda x: (not x["overdue"], x["due"], x["who"]))
        slipped.sort(key=lambda x: (x["due"], x["who"]))
        shown, late = fair(due, PANEL_MAX), fair(slipped, SLIPPED_MAX)
        several = len(people) > 1
        return {
            "items": [
                {
                    "id": n,
                    "text": x["text"],
                    "done": False,
                    "overdue": x["overdue"],
                    "today": not x["overdue"],
                    **({"who": x["who"]} if several else {}),
                }
                for n, x in enumerate(shown)
            ],
            "open": totals[0],
            "today": totals[0],
            "more": totals[0] - len(shown),
            "slipped": totals[1],
            "slipped_items": [x["text"] for x in late],
            "slipped_who": [x["who"] for x in late] if several else [],
            "people": [
                {"name": m.name, "badge": m.letters, "color": m.color, "ink": m.ink, "since": since.get(n)}
                for n, m in enumerate(marks)
            ]
            if several
            else [],
            "old": [{"name": marks[n].name, "since": at} for n, at in since.items()],
            "kiosk": True,
        }

    def text(self, now: datetime | None = None) -> str:
        """What the display may say: the rows of its screen with the person's name first, and the counts."""
        view = self.view(now)
        names = [p["name"] for p in view["people"]]
        lines = [
            f"- {names[i['who']] + ': ' if names else ''}{i['text']} "
            f"({'overdue' if i['overdue'] else 'today'})"
            for i in view["items"]
        ] or ["Nothing due today."]
        if view["more"]:
            lines.append(f"and {view['more']} more due")
        if view["slipped"]:
            lines.append(f"{view['slipped']} slipped (more than {SLIP_DAYS} days late)")
        lines += [f"({o['name']}'s to-dos are from {o['since']}, not newer)" for o in view["old"]]
        return "\n".join(lines)
