"""Schedule strings -> next/last run. Works on naive local wall-clock datetimes (DST-safe by design)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
_ALIASES = {"daily": set(range(7)), "weekdays": set(range(5)), "weekends": {5, 6}}
_TIME = re.compile(r"(\d{1,2}):(\d{2})")


@dataclass(frozen=True)
class Schedule:
    rules: tuple[tuple[frozenset[int], time], ...] = ()
    once: datetime | None = None
    monthly: tuple[tuple[frozenset[int], time], ...] = ()
    """(days of the month, time), e.g. ``day1 09:00`` = the 1st of every month."""

    def slots_on(self, d: date) -> list[datetime]:
        if self.once is not None:
            return [self.once] if self.once.date() == d else []
        slots = [datetime.combine(d, t) for days, t in self.rules if d.weekday() in days]
        slots += [datetime.combine(d, t) for days, t in self.monthly if d.day in days]
        return sorted(slots)

    def last_slot(self, now: datetime) -> datetime | None:
        """Most recent slot at or before `now`."""
        if self.once is not None:
            return self.once if self.once <= now else None
        for back in range(8):
            past = [s for s in self.slots_on(now.date() - timedelta(days=back)) if s <= now]
            if past:
                return past[-1]
        return None

    def next_run(self, now: datetime) -> datetime | None:
        """First slot strictly after `now`."""
        if self.once is not None:
            return self.once if self.once > now else None
        for ahead in range(40 if self.monthly else 8):
            future = [s for s in self.slots_on(now.date() + timedelta(days=ahead)) if s > now]
            if future:
                return future[0]
        return None

    def shifted(self, minutes: int) -> Schedule:
        """Every slot `minutes` earlier (clamped to 00:00 of the same day)."""

        def sh(t: time) -> time:
            base = datetime.combine(date(2000, 1, 2), t) - timedelta(minutes=minutes)
            return base.time() if base.date() == date(2000, 1, 2) else time(0, 0)

        return Schedule(
            tuple((d, sh(t)) for d, t in self.rules), monthly=tuple((d, sh(t)) for d, t in self.monthly)
        )


def _parse_time(s: str) -> time:
    m = _TIME.fullmatch(s.strip())
    if not m or int(m[1]) > 23 or int(m[2]) > 59:
        raise ValueError(f"Invalid time '{s}': use HH:MM.")
    return time(int(m[1]), int(m[2]))


def parse_schedule(text: str) -> Schedule:
    """ "daily HH:MM" | "weekdays HH:MM" | "weekends HH:MM" | "mon,wed HH:MM" | "day1 HH:MM" (1st of the
    month; "day1,day15") | "once YYYY-MM-DD HH:MM".

    Several recurring rules can be joined with ";"."""
    text = " ".join(text.lower().split())
    if text.startswith("once "):
        try:
            return Schedule(once=datetime.strptime(text[5:].strip(), "%Y-%m-%d %H:%M"))
        except ValueError:
            raise ValueError("Invalid once schedule: use 'once YYYY-MM-DD HH:MM'.") from None
    rules: list[tuple[frozenset[int], time]] = []
    monthly: list[tuple[frozenset[int], time]] = []
    for part in text.split(";"):
        words = part.strip().split(" ")
        if len(words) != 2:
            raise ValueError(f"Invalid schedule '{part.strip()}': use '<days> HH:MM'.")
        spec, at = words
        if spec.startswith("day") and spec[3:4].isdigit():
            try:
                nums = {int(n) for n in spec[3:].split(",day") if n}
            except ValueError:
                nums = set()
            if not nums or not all(1 <= n <= 28 for n in nums):
                raise ValueError(f"Invalid month day in '{spec}': use day1 … day28 (e.g. day1,day15).")
            monthly.append((frozenset(nums), _parse_time(at)))
            continue
        if spec in _ALIASES:
            days = set(_ALIASES[spec])
        else:
            names = spec.split(",")
            if not all(n in DAYS for n in names):
                raise ValueError(f"Unknown day in '{spec}': use daily, weekdays, weekends or mon,tue,….")
            days = {DAYS.index(n) for n in names}
        rules.append((frozenset(days), _parse_time(at)))
    return Schedule(tuple(rules), monthly=tuple(monthly))
