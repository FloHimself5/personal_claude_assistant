# ruff: noqa: E501
"""Period phrases -> (since, until, label): "2025", "last month", "this year", "jan-mar", "2025-03", "q1 2025",
"last 30 days" (EN + DE). Pure; ``None`` when the text is not a period."""

from __future__ import annotations

import calendar
import re
from datetime import date, timedelta

MONTHS = {
    "jan": 1, "january": 1, "januar": 1, "feb": 2, "february": 2, "februar": 2, "mar": 3, "march": 3, "maerz": 3,
    "märz": 3, "mär": 3, "apr": 4, "april": 4, "may": 5, "mai": 5, "jun": 6, "june": 6, "juni": 6, "jul": 7,
    "july": 7, "juli": 7, "aug": 8, "august": 8, "sep": 9, "sept": 9, "september": 9, "oct": 10, "okt": 10,
    "october": 10, "oktober": 10, "nov": 11, "november": 11, "dec": 12, "dez": 12, "december": 12,
    "dezember": 12,
}  # fmt: skip
THIS = ("this", "current", "dieses", "diesen", "aktuell", "aktuelles", "aktuellen", "laufendes")
LAST = ("last", "previous", "past", "letzte", "letzten", "letztes", "vorige", "vorigen", "vergangenes")
UNITS = {
    "month": "month", "monat": "month", "monats": "month", "year": "year", "jahr": "year", "jahres": "year",
    "quarter": "quarter", "quartal": "quarter", "week": "week", "woche": "week",
}  # fmt: skip


def _month_range(y: int, m: int) -> tuple[date, date]:
    return date(y, m, 1), date(y, m, calendar.monthrange(y, m)[1])


def _span(y1: int, m1: int, y2: int, m2: int) -> tuple[date, date]:
    return date(y1, m1, 1), _month_range(y2, m2)[1]


def _label(a: date, b: date) -> str:
    return f"{a.isoformat()} .. {b.isoformat()}"


def parse_period(text: str, today: date) -> tuple[str, str, str] | None:
    """(since, until, label) as ISO dates (inclusive), or None."""
    t = " ".join(text.casefold().replace("–", "-").replace("—", "-").split())
    if not t:
        return None
    r = _parse(t, today)
    return (r[0].isoformat(), r[1].isoformat(), _label(*r)) if r else None


def _parse(t: str, today: date) -> tuple[date, date] | None:
    if t in ("all", "alle", "alles", "all time", "ever", "gesamt"):
        return date(1900, 1, 1), date(9999, 12, 31)
    if t in ("today", "heute"):
        return today, today
    if t in ("yesterday", "gestern"):
        return today - timedelta(days=1), today - timedelta(days=1)
    if m := re.fullmatch(r"(?:last|past|letzte[n]?)\s+(\d{1,4})\s*(?:d|days?|tage[n]?)", t) or re.fullmatch(
        r"(\d{1,4})\s*d", t
    ):
        return today - timedelta(days=int(m[1]) - 1), today
    if m := re.fullmatch(r"(?:last|past|letzte[n]?)\s+(\d{1,3})\s*(?:months?|monate[n]?)", t):
        n = int(m[1])
        y, mo = today.year, today.month - n + 1
        while mo < 1:
            y, mo = y - 1, mo + 12
        return date(y, mo, 1), today
    if m := re.fullmatch(r"(\d{4})", t):
        return date(int(m[1]), 1, 1), date(int(m[1]), 12, 31)
    if m := re.fullmatch(r"(\d{4})[-/](\d{1,2})", t):
        return _month_range(int(m[1]), int(m[2])) if 1 <= int(m[2]) <= 12 else None
    if m := re.fullmatch(r"q([1-4])(?:\s+(\d{4}))?", t):
        q, y = int(m[1]), int(m[2] or today.year)
        return _span(y, 3 * q - 2, y, 3 * q)
    words = t.split()
    if len(words) == 2 and words[0] in THIS + LAST and words[1] in UNITS:
        return _relative(words[0] in LAST, UNITS[words[1]], today)
    if t in ("ytd", "year to date"):
        return date(today.year, 1, 1), today
    if m := re.fullmatch(r"([a-zäöü]+)\s*-\s*([a-zäöü]+)(?:\s+(\d{4}))?", t):
        a, b = MONTHS.get(m[1]), MONTHS.get(m[2])
        if a and b:
            y = int(m[3] or today.year)
            if not m[3] and date(y - (b < a), a, 1) > today:
                y -= 1
            return _span(y - (b < a), a, y, b)
    if m := re.fullmatch(r"([a-zäöü]+)(?:\s+(\d{4}))?", t):
        if mo := MONTHS.get(m[1]):
            # without a year: the latest one ("december" asked in January is last month)
            return _month_range(int(m[2] or today.year - (mo > today.month)), mo)
    return None


def _relative(last: bool, unit: str, today: date) -> tuple[date, date]:
    if unit == "week":
        start = today - timedelta(days=today.weekday() + (7 if last else 0))
        return start, start + timedelta(days=6)
    if unit == "month":
        y, m = today.year, today.month - (1 if last else 0)
        if m < 1:
            y, m = y - 1, 12
        return _month_range(y, m)
    if unit == "quarter":
        q = (today.month - 1) // 3 - (1 if last else 0)
        y = today.year
        if q < 0:
            y, q = y - 1, 3
        return _span(y, 3 * q + 1, y, 3 * q + 3)
    y = today.year - (1 if last else 0)
    return date(y, 1, 1), date(y, 12, 31)
