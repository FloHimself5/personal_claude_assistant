"""Natural-language quick add (EN + DE basics): "buy milk tomorrow 18:00 !high every week #errands".

Pure function, no I/O. Recognised (case-insensitive): day (today/heute, tomorrow/morgen, day after tomorrow/
übermorgen, weekday names, YYYY-MM-DD, DD.MM.), time (18:00, 6pm, 18 Uhr), priority (!high !low !normal,
wichtig), repeat (every day/week/month/weekday, every monday, jeden Tag, täglich ...), project (#name),
reminder (remind 17:30 / erinnere 17:30), "next week" (the coming Monday), "in 3 days/weeks", and "someday"
(no date; the result gets `kind: "someday"`). `parse_when` reads just a reschedule phrase."""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta
from typing import Any

_DAYS = {
    "monday": 0, "mon": 0, "montag": 0,
    "tuesday": 1, "tue": 1, "dienstag": 1,
    "wednesday": 2, "wed": 2, "mittwoch": 2,
    "thursday": 3, "thu": 3, "donnerstag": 3,
    "friday": 4, "fri": 4, "freitag": 4,
    "saturday": 5, "sat": 5, "samstag": 5,
    "sunday": 6, "sun": 6, "sonntag": 6,
}  # fmt: skip
_DAY_RE = "|".join(sorted(_DAYS, key=len, reverse=True))
_PRE = r"(?:(?:on|next|am|nächsten|naechsten|kommenden)\s+)?"
_TIME = r"(?:(?:at|um)\s+)?(?:(\d{1,2}):(\d{2})|(\d{1,2})\s?(am|pm)|(\d{1,2})\s?uhr)"

_PROJECT = re.compile(r"(?:^|\s)#([\w-]+)", re.I)
_PRIO = re.compile(r"(?:^|\s)(?:!(high|hoch|low|niedrig|normal)|(wichtig|urgent))(?=\s|$)", re.I)
_REMIND = re.compile(rf"\b(?:remind(?:\s+me)?|erinnere?(?:\s+mich)?|erinnern)\s+{_TIME}", re.I)
_EVERY_WEEKDAYS = re.compile(r"\b(?:every\s+weekdays?|werktags|jeden\s+werktag)\b", re.I)
_EVERY_DAY = re.compile(r"\b(?:every\s+day|jeden\s+tag|täglich|taeglich|daily)\b", re.I)
_EVERY_WEEK = re.compile(r"\b(?:every\s+week|jede\s+woche|wöchentlich|woechentlich|weekly)\b", re.I)
_EVERY_MONTH = re.compile(r"\b(?:every\s+month|jeden\s+monat|monatlich|monthly)\b", re.I)
_EVERY_NAMED = re.compile(rf"\b(?:every|jeden|jede)\s+({_DAY_RE})\b", re.I)
_ISO = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")
_DOTTED = re.compile(r"\b(?:am\s+)?(\d{1,2})\.(\d{1,2})\.(?:(\d{4}))?(?!\d)", re.I)
_REL = re.compile(r"\b(today|heute|tomorrow|morgen|day after tomorrow|übermorgen|uebermorgen)\b", re.I)
_NAMED = re.compile(rf"\b{_PRE}({_DAY_RE})\b", re.I)
_SOMEDAY = re.compile(r"\b(?:someday|some day|irgendwann|eventually)\b", re.I)
_NEXT_WEEK = re.compile(r"\b(?:next week|nächste woche|naechste woche|kommende woche)\b", re.I)
_IN_N = re.compile(r"\b(?:in|em)\s+(\d{1,3})\s+(days?|tagen?|weeks?|wochen?)\b", re.I)
_TIME_RE = re.compile(rf"\b{_TIME}", re.I)
_REL_DAYS = {"today": 0, "heute": 0, "tomorrow": 1, "morgen": 1}


def _clock(m: re.Match[str]) -> tuple[int, int] | None:
    """(hour, minute) from a `_TIME` match (groups 1-5 relative to the match), or None when out of range."""
    base = m.re.groups - 5 + 1  # the _TIME groups are the last five of every pattern using it
    g = [m.group(base + i) for i in range(5)]
    if g[0]:
        h, mi = int(g[0]), int(g[1])
    elif g[2]:
        h, mi = int(g[2]) % 12 + (12 if g[3].lower() == "pm" else 0), 0
    else:
        h, mi = int(g[4]), 0
    return (h, mi) if h < 24 and mi < 60 else None


def _cut(text: str, m: re.Match[str]) -> str:
    return (text[: m.start()] + " " + text[m.end() :]).strip()


def _next_weekday(today: date, wd: int) -> date:
    """The first `wd` strictly after `today`."""
    return today + timedelta(days=(wd - today.weekday() - 1) % 7 + 1)


def _at(now: datetime, hm: tuple[int, int]) -> datetime:
    return now.replace(hour=hm[0], minute=hm[1], second=0, microsecond=0)


def parse_quick(text: str, now: datetime) -> dict[str, Any]:
    """`{text, due, priority, repeat, project, remind_at}` (None/"none" when absent); ValueError: no text."""
    today = now.date()
    rest = " ".join(text.split())
    out: dict[str, Any] = {
        "due": None,
        "priority": "none",
        "repeat": "none",
        "project": None,
        "remind_at": None,
    }

    if m := _PROJECT.search(rest):
        out["project"] = m.group(1)
        rest = _cut(rest, m)
    if m := _PRIO.search(rest):
        word = (m.group(1) or "high").lower()
        out["priority"] = {"hoch": "high", "niedrig": "low"}.get(word, word)
        rest = _cut(rest, m)

    day: date | None = None
    for rx, rule in (
        (_EVERY_WEEKDAYS, "weekdays"),
        (_EVERY_DAY, "daily"),
        (_EVERY_WEEK, "weekly"),
        (_EVERY_MONTH, "monthly"),
    ):
        if m := rx.search(rest):
            out["repeat"] = rule
            rest = _cut(rest, m)
            break
    else:
        if m := _EVERY_NAMED.search(rest):
            out["repeat"] = "weekly"
            day = _next_weekday(today - timedelta(days=1), _DAYS[m.group(1).lower()])
            rest = _cut(rest, m)

    if m := _SOMEDAY.search(rest):
        out["kind"] = "someday"
        rest = _cut(rest, m)

    remind: tuple[int, int] | None = None
    if m := _REMIND.search(rest):
        remind = _clock(m)
        rest = _cut(rest, m)

    if m := _ISO.search(rest):
        try:
            day = date(int(m[1]), int(m[2]), int(m[3]))
            rest = _cut(rest, m)
        except ValueError:
            pass
    elif m := _DOTTED.search(rest):
        try:
            y = int(m[3]) if m[3] else today.year
            day = date(y, int(m[2]), int(m[1]))
            if not m[3] and day < today:
                day = day.replace(year=y + 1)
            rest = _cut(rest, m)
        except ValueError:
            pass
    elif m := _NEXT_WEEK.search(rest):
        day = _next_weekday(today, 0)
        rest = _cut(rest, m)
    elif m := _IN_N.search(rest):
        n = int(m[1]) * (7 if m[2].lower().startswith("w") else 1)
        day = today + timedelta(days=n)
        rest = _cut(rest, m)
    elif m := _REL.search(rest):
        day = today + timedelta(days=_REL_DAYS.get(m.group(1).lower(), 2))
        rest = _cut(rest, m)
    elif day is None and (m := _NAMED.search(rest)):
        day = _next_weekday(today, _DAYS[m.group(1).lower()])
        rest = _cut(rest, m)

    clock: tuple[int, int] | None = None
    if (m := _TIME_RE.search(rest)) and (clock := _clock(m)):
        rest = _cut(rest, m)

    if clock and day is None:
        day = today if _at(now, clock) > now else today + timedelta(1)
    if day is not None:
        out["due"] = f"{day:%Y-%m-%d}" + (f" {clock[0]:02d}:{clock[1]:02d}" if clock else "")
    if remind:
        rday = day or (today if _at(now, remind) > now else today + timedelta(1))
        out["remind_at"] = f"{rday:%Y-%m-%d} {remind[0]:02d}:{remind[1]:02d}"

    out["text"] = " ".join(rest.split()).strip(" ,;-")
    if not out["text"]:
        raise ValueError("Empty text.")
    return out


def parse_when(phrase: str, now: datetime) -> tuple[str | None, str | None]:
    """`(due, kind)` for a reschedule/snooze phrase: "tomorrow", "next week", "friday", "in 3 days",
    "YYYY-MM-DD[ HH:MM]" (underscores read as spaces); "someday" -> `(None, "someday")`."""
    p = " ".join(phrase.replace("_", " ").split())
    if _SOMEDAY.fullmatch(p):
        return None, "someday"
    try:
        out = parse_quick(f"x {p}", now)
    except ValueError:
        out = {}
    if not out.get("due"):
        raise ValueError("Could not read the date: use tomorrow, next week, someday or YYYY-MM-DD.")
    return out["due"], None
