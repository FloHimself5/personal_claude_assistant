"""Natural-language event drafts and the week agenda (German + English), no model, no dependency.

`parse_event("Dentist Tuesday 3 pm", now)` -> `Draft(title, day, at)`; `week_agenda` formats the next days
with free evenings marked. Rules for relative days: a bare weekday is its next occurrence after today (on a
Tuesday "Tuesday" means next week); "next Tuesday" / "nächsten Dienstag" is that weekday in the next calendar
week (Monday-based). A time needs an unambiguous form (15:00, 15 Uhr, 3 pm); a bare "at 3" is flagged
`ambiguous_time` instead of guessed."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

from .client import Event
from .format import day_lines, on_day

EVENING_START = time(18, 0)
EVENING_END = time(22, 0)

WEEKDAYS: dict[str, int] = {
    "monday": 0, "montag": 0, "tuesday": 1, "tues": 1, "dienstag": 1, "wednesday": 2, "mittwoch": 2,
    "thursday": 3, "thurs": 3, "donnerstag": 3, "friday": 4, "freitag": 4, "saturday": 5,
    "samstag": 5, "sonnabend": 5, "sunday": 6, "sonntag": 6,
}  # fmt: skip
MONTHS: dict[str, int] = {
    "january": 1, "januar": 1, "february": 2, "februar": 2, "march": 3, "märz": 3, "maerz": 3,
    "april": 4, "may": 5, "mai": 5, "june": 6, "juni": 6, "july": 7, "juli": 7, "august": 8,
    "september": 9, "october": 10, "oktober": 10, "november": 11, "december": 12, "dezember": 12,
}  # fmt: skip
_WD = "|".join(sorted(WEEKDAYS, key=len, reverse=True))
_MO = "|".join(sorted(MONTHS, key=len, reverse=True))

_NEXT = r"(?:(?P<mod>next|this|coming|nächsten?|naechsten?|kommenden?|diesen?)\s+)?"
_ON = r"(?:\b(?:on|am)\s+)?"
_RX_REL = re.compile(
    r"\b(?P<rel>day after tomorrow|übermorgen|uebermorgen|tomorrow|morgen|today|heute)\b", re.I
)
_RX_WD = re.compile(_ON + _NEXT + rf"\b(?P<wd>{_WD})\b", re.I)
_RX_ISO = re.compile(r"\b(?P<y>\d{4})-(?P<m>\d{1,2})-(?P<d>\d{1,2})\b")
_RX_DOT = re.compile(r"(?<![\d:])(?P<d>\d{1,2})\.(?P<m>\d{1,2})\.(?:(?P<y>\d{4}))?(?!\d)")
_RX_DMON = re.compile(
    rf"\b(?P<d>\d{{1,2}})(?:st|nd|rd|th)?\.?\s+(?:of\s+)?(?P<mon>{_MO})\b(?:\s+(?P<y>\d{{4}}))?", re.I
)
_RX_MOND = re.compile(rf"\b(?P<mon>{_MO})\s+(?P<d>\d{{1,2}})(?:st|nd|rd|th)?\b(?:,?\s+(?P<y>\d{{4}}))?", re.I)
_RX_TIME_COLON = re.compile(
    r"(?:\b(?:at|um|ab)\s+)?(?<![\d.])(?P<h>[01]?\d|2[0-3]):(?P<mi>[0-5]\d)\s*"
    r"(?P<ap>a\.?m\.?|p\.?m\.?)?(?:\s*uhr\b)?",
    re.I,
)
_RX_TIME_AP = re.compile(
    r"(?:\b(?:at|um)\s+)?(?<![\d.:])(?P<h>1[0-2]|0?[1-9])\s*(?P<ap>a\.?m\.?|p\.?m\.?)(?![a-z])", re.I
)
_RX_TIME_UHR = re.compile(
    r"(?:\b(?:um|at|ab)\s+)?(?<![\d.:])(?P<h>[01]?\d|2[0-3])(?:[.](?P<mi>[0-5]\d))?\s*uhr\b", re.I
)
_RX_TIME_NOON = re.compile(r"\b(?P<noon>noon|midday|mittags?)\b", re.I)
_RX_BARE_AT = re.compile(r"\b(?:at|um)\s+\d{1,2}\b(?!\s*[.:])", re.I)

_LEAD = re.compile(
    r"^\s*(?:(?:please|bitte)\s+)?(?:(?:add|schedule|book|create|put|make|set up|trag|trage|leg|lege)\s+)?"
    r"(?:(?:an?|ein|einen|eine|neuen|neuer)\s+)?(?:(?:appointment|termin)\s*:?\s*)?"
    r"(?:(?:called|named|for|namens|für|fuer)\s+)?",
    re.I,
)
_TRAIL = re.compile(
    r"\s*(?:(?:to|in|into|on)\s+(?:my\s+)?calendar|in\s+(?:den|meinen)\s+kalender|im\s+kalender|"
    r"(?:ein|an)?tragen|eintragen|please|bitte)\s*$",
    re.I,
)
_FILLER = re.compile(r"\b(?:on|at|um|am|for|für|fuer|the|den|dem)\s*$|^\s*(?:on|at|um|am)\b", re.I)


@dataclass(frozen=True)
class Draft:
    title: str
    day: date
    at: time | None = None
    ambiguous_time: bool = False
    """The text has a bare hour ("at 3") that could be am or pm: ask instead of guessing."""

    def start_text(self) -> str:
        return f"{self.day.isoformat()} {self.at:%H:%M}" if self.at else self.day.isoformat()


def _cut(text: str, m: re.Match[str]) -> str:
    return text[: m.start()] + " " + text[m.end() :]


def _weekday_date(today: date, wd: int, mod: str) -> date:
    mod = (mod or "").lower()
    if mod.startswith(("next", "nächst", "naechst", "komm")):
        monday_next = today - timedelta(days=today.weekday()) + timedelta(days=7)
        return monday_next + timedelta(days=wd)
    delta = (wd - today.weekday()) % 7 or 7
    return today + timedelta(days=delta)


def _time_of(text: str) -> tuple[time | None, str, bool]:
    """(time, text without it, ambiguous)."""
    if m := _RX_TIME_AP.search(text):
        h = int(m["h"]) % 12 + (12 if m["ap"].lower().startswith("p") else 0)
        return time(h, 0), _cut(text, m), False
    if m := _RX_TIME_COLON.search(text):
        h = int(m["h"])
        if m["ap"]:
            if h > 12 or h == 0:
                return None, text, False
            h = h % 12 + (12 if m["ap"].lower().startswith("p") else 0)
        return time(h, int(m["mi"])), _cut(text, m), False
    if m := _RX_TIME_UHR.search(text):
        return time(int(m["h"]), int(m["mi"] or 0)), _cut(text, m), False
    if m := _RX_TIME_NOON.search(text):
        return time(12, 0), _cut(text, m), False
    return None, text, bool(_RX_BARE_AT.search(text))


def _date_of(text: str, today: date) -> tuple[date | None, str]:
    if m := _RX_ISO.search(text):
        try:
            return date(int(m["y"]), int(m["m"]), int(m["d"])), _cut(text, m)
        except ValueError:
            return None, text
    for rx in (_RX_DOT, _RX_DMON, _RX_MOND):
        if m := rx.search(text):
            mon = int(m["m"]) if "m" in rx.groupindex else MONTHS[m["mon"].lower()]
            try:
                d = date(int(m["y"]) if m["y"] else today.year, mon, int(m["d"]))
            except ValueError:
                return None, text
            if not m["y"] and d < today:
                d = d.replace(year=d.year + 1)
            return d, _cut(text, m)
    if m := _RX_REL.search(text):
        rel = m["rel"].lower()
        shift = {"day after tomorrow": 2, "übermorgen": 2, "uebermorgen": 2, "tomorrow": 1, "morgen": 1}
        return today + timedelta(days=shift.get(rel, 0)), _cut(text, m)
    if m := _RX_WD.search(text):
        return _weekday_date(today, WEEKDAYS[m["wd"].lower()], m["mod"] or ""), _cut(text, m)
    return None, text


def find_date(text: str, today: date) -> date | None:
    """The first date in free text (ISO, 17.12., 17. Dezember, morgen, Thursday, ...), None without one."""
    return _date_of(text, today)[0]


def find_time(text: str) -> time | None:
    """The first unambiguous time in free text (15:30, 15 Uhr, 3 pm), None without one."""
    return _time_of(text)[0]


def _title_of(text: str) -> str:
    t = " ".join(text.replace(",", " ").split())
    for _ in range(3):
        t = _TRAIL.sub("", _LEAD.sub("", t, count=1)).strip(" ,.:;-")
        t = _FILLER.sub("", t).strip(" ,.:;-")
    return (t[:1].upper() + t[1:]) if t else ""


def parse_event(text: str, now: datetime) -> Draft | None:
    """A draft from "Dentist Tuesday 3 pm" / "Zahnarzt Dienstag 15 Uhr"; None without a date or a title."""
    text = " ".join(str(text).split())
    if not text or len(text) > 200:
        return None
    day, rest = _date_of(text, now.date())
    if day is None:
        return None
    at, rest, ambiguous = _time_of(rest)
    title = _title_of(rest)
    if not title:
        return None
    return Draft(title, day, at, ambiguous)


# ---- week agenda ---------------------------------------------------------------------------------


def _blocks_evening(e: Event, day: date) -> bool:
    if e.all_day:
        return False
    assert isinstance(e.start, datetime) and isinstance(e.end, datetime)
    tz = e.start.tzinfo
    lo, hi = datetime.combine(day, EVENING_START, tz), datetime.combine(day, EVENING_END, tz)
    return e.start < hi and e.end > lo


def evening_free(events: list[Event], day: date) -> bool:
    return not any(on_day(e, day) and _blocks_evening(e, day) for e in events)


def week_agenda(events: list[Event], start: date, days: int = 7) -> str:
    """Compact agenda: a heading per day (free evenings marked), then that day's events."""
    out: list[str] = []
    for i in range(days):
        d = start + timedelta(days=i)
        lines = day_lines(events, d, cal=False)
        mark = " · free evening" if evening_free(events, d) else ""
        tag = " (today)" if i == 0 else ""
        out.append(f"{d:%a %d.%m.}{tag}{mark}" + ("" if lines else " · no events"))
        out.extend(f"  {x}" for x in lines)
    return "\n".join(out)
