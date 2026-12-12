"""State of the brief2 briefing in the kv store: per-person section prefs (B41), the "for tomorrow" note,
section open/shown counts for the monthly "drop sections you never open?" question, yesterday's content
hashes (novelty), the recent "one thing" picks and the last joke."""

from __future__ import annotations

import hashlib
import json
from datetime import date, datetime, timedelta
from typing import Any

from ..board.store import KvStore
from .brief_rules import IMPORTANCE, MODES
from .brief_sections import SWITCHES

SECTIONS = tuple(IMPORTANCE)
DEFAULT_PERSON = "default"
MIN_SHOWN = 10
"""A section must have been shown this often in the period before it is suggested for dropping."""
MAX_NOTE = 300


def _load(raw: str | None, default: Any) -> Any:
    try:
        data = json.loads(raw) if raw else default
    except ValueError:
        return default
    return data if isinstance(data, type(default)) else default


class BriefPrefs:
    def __init__(self, kv: KvStore) -> None:
        self.kv = kv

    # --- per-person section modes ----------------------------------------------------------------

    def get(self, person: str = DEFAULT_PERSON) -> dict[str, str]:
        raw = _load(self.kv.get(f"brief:prefs:{person}"), {})
        return {k: v for k, v in raw.items() if k in SECTIONS and v in MODES and v != "normal"}

    def put(self, prefs: dict[str, str], person: str = DEFAULT_PERSON) -> dict[str, str]:
        """Replace the person's prefs; unknown sections or modes raise ValueError."""
        for k, v in prefs.items():
            if k not in SECTIONS:
                raise ValueError(f"unknown section {k!r} (one of: {', '.join(SECTIONS)})")
            if v not in MODES:
                raise ValueError(f"unknown mode {v!r} (one of: {', '.join(MODES)})")
        clean = {k: v for k, v in prefs.items() if v != "normal"}
        self.kv.set(f"brief:prefs:{person}", json.dumps(clean))
        return clean

    def set(self, section: str, mode: str, person: str = DEFAULT_PERSON) -> dict[str, str]:
        return self.put({**self.get(person), section: mode}, person)

    # --- per-section on/off switches of the sectioned brief (routines/brief_sections.py) -------------

    def switches(self, person: str = DEFAULT_PERSON) -> dict[str, bool]:
        """The person's explicit switches only (the caller layers config and defaults under them)."""
        raw = _load(self.kv.get(f"brief:switches:{person}"), {})
        return {k: v for k, v in raw.items() if k in SWITCHES and isinstance(v, bool)}

    def put_switches(self, switches: dict[str, bool], person: str = DEFAULT_PERSON) -> dict[str, bool]:
        """Merge `switches` into the person's; unknown keys or non-booleans raise ValueError."""
        for k, v in switches.items():
            if k not in SWITCHES:
                raise ValueError(f"unknown section {k!r} (one of: {', '.join(SWITCHES)})")
            if not isinstance(v, bool):
                raise ValueError(f"switch {k!r} must be true or false")
        merged = {**self.switches(person), **switches}
        self.kv.set(f"brief:switches:{person}", json.dumps(merged))
        return merged

    # --- "for tomorrow" free text ------------------------------------------------------------------

    def set_tomorrow(self, text: str, now: datetime) -> str:
        """Note for the next briefing (today's if it has not run yet is the caller's call: pass `now`)."""
        day = (now.date() + timedelta(days=1)).isoformat()
        text = " ".join(text.split())[:MAX_NOTE]
        self.kv.set("brief:tomorrow", json.dumps({"for": day, "text": text}))
        return day

    def tomorrow(self, today: date) -> str | None:
        data = _load(self.kv.get("brief:tomorrow"), {})
        return data.get("text") if data.get("for") == today.isoformat() and data.get("text") else None

    # --- B51: the week's goals (asked once on Monday, picked per day by B21) -------------------------

    @staticmethod
    def monday(day: date) -> str:
        return (day - timedelta(days=day.weekday())).isoformat()

    def _goals(self) -> dict[str, Any]:
        return _load(self.kv.get("brief:goals"), {})

    def goals(self, today: date) -> list[str]:
        data = self._goals()
        return list(data.get("items") or []) if data.get("week") == self.monday(today) else []

    def add_goal(self, text: str, today: date, limit: int = 3) -> list[str]:
        """Adds a goal of this week (max `limit`, no duplicates); returns the week's goals."""
        items = self.goals(today)
        text = " ".join(text.split())[:120]
        if text and text not in items and len(items) < limit:
            items.append(text)
        data = {**self._goals(), "week": self.monday(today), "items": items}
        self.kv.set("brief:goals", json.dumps(data))
        return items

    def goals_asked(self, today: date) -> bool:
        return self._goals().get("asked") == self.monday(today)

    def mark_goals_asked(self, today: date) -> None:
        data = self._goals()
        if data.get("week") != self.monday(today):
            data = {"week": self.monday(today), "items": []}
        self.kv.set("brief:goals", json.dumps({**data, "asked": self.monday(today)}))

    # --- the last brief (the app's Today hero) ---------------------------------------------------

    def save_last(self, snapshot: dict[str, Any]) -> None:
        self.kv.set("brief:last", json.dumps(snapshot))

    def last(self, today: date) -> dict[str, Any]:
        data = _load(self.kv.get("brief:last"), {})
        return data if data.get("date") == today.isoformat() else {}

    # --- one thing history / joke ----------------------------------------------------------------

    def picks(self) -> list[dict[str, str]]:
        return _load(self.kv.get("brief:picks"), [])

    def record_pick(self, key: str, today: date) -> None:
        keep = [p for p in self.picks() if p.get("date") != today.isoformat()][-6:]
        keep.append({"date": today.isoformat(), "key": key})
        self.kv.set("brief:picks", json.dumps(keep))

    def last_joke(self) -> date | None:
        raw = self.kv.get("brief:joke")
        try:
            return date.fromisoformat(raw) if raw else None
        except ValueError:
            return None

    def record_joke(self, today: date) -> None:
        self.kv.set("brief:joke", today.isoformat())

    # --- novelty: content hash vs yesterday ---------------------------------------------------------

    @staticmethod
    def digest(lines: list[str]) -> str:
        return hashlib.sha1("\n".join(lines).encode()).hexdigest()[:12]

    def _hashes(self, today: date) -> dict[str, str]:
        """Hashes of the last day before `today` (a re-run on the same day compares with yesterday's too)."""
        data = _load(self.kv.get("brief:hashes"), {})
        return data.get("prev", {}) if data.get("date") == today.isoformat() else data.get("cur", {})

    def changed(self, contents: dict[str, list[str]], today: date) -> set[str]:
        """Sections whose lines differ from yesterday's run (never seen = changed)."""
        old = self._hashes(today)
        return {k for k, v in contents.items() if old.get(k) != self.digest(v)}

    def remember(self, contents: dict[str, list[str]], today: date) -> None:
        prev = self._hashes(today)
        cur = {k: self.digest(v) for k, v in contents.items()}
        self.kv.set("brief:hashes", json.dumps({"date": today.isoformat(), "cur": cur, "prev": prev}))

    # --- shown / opened counts and the monthly question ---------------------------------------------

    def _stats(self) -> dict[str, Any]:
        return _load(self.kv.get("brief:stats"), {})

    def shown(self, sections: list[str]) -> None:
        st = self._stats()
        for k in sections:
            row = st.setdefault(k, {"shown": 0, "opened": 0})
            row["shown"] += 1
        self.kv.set("brief:stats", json.dumps(st))

    def opened(self, section: str) -> None:
        """A section was opened (app: expanded; Discord: a button of the section pressed)."""
        if section not in SECTIONS and section not in SWITCHES:
            raise ValueError(f"unknown section {section!r}")
        st = self._stats()
        row = st.setdefault(section, {"shown": 0, "opened": 0})
        row["opened"] += 1
        st["_tracking"] = True
        self.kv.set("brief:stats", json.dumps(st))

    def suggest_drop(self, now: datetime, prefs: dict[str, str] | None = None) -> str | None:
        """Once a month: a section shown at least MIN_SHOWN times and never opened (only when opens are
        tracked at all, i.e. some section was opened once). Starts a new period either way."""
        month = f"{now:%Y-%m}"
        if self.kv.get("brief:suggested") == month:
            return None
        st = self._stats()
        if self.kv.get("brief:suggested") is None:  # first run: start the period, ask next month
            self.kv.set("brief:suggested", month)
            return None
        self.kv.set("brief:suggested", month)
        tracked = bool(st.get("_tracking"))
        prefs = prefs or {}
        found = next(
            (
                k
                for k in SECTIONS
                if isinstance(st.get(k), dict)
                and st[k]["shown"] >= MIN_SHOWN
                and st[k]["opened"] == 0
                and prefs.get(k) != "off"
                and k not in ("alerts", "today")
            ),
            None,
        )
        self.kv.set(
            "brief:stats",
            json.dumps({k: {"shown": 0, "opened": 0} for k in SECTIONS} | {"_tracking": tracked}),
        )
        return found if tracked else None
