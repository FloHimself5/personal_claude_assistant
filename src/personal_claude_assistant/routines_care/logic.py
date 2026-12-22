"""Pure scheduling for care reminders: what to announce, who gets the one follow-up."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta

DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


@dataclass(frozen=True)
class Med:
    id: int
    text: str
    time: str  # "HH:MM"
    days: tuple[str, ...]  # weekday keys; all seven = daily
    enabled: bool = True
    pack_size: int | None = None
    """A28: units in a pack (tablets, ...); with `supply` it lets Jarvis estimate when the stock runs out."""
    per_dose: float = 1.0
    supply: float | None = None
    """Units on hand on `supply_day` (None = not tracked)."""
    supply_day: str = ""
    needs_rx: bool = False
    refill_for: str = ""
    """The run-out day a refill proposal was made for (once per run-out)."""


@dataclass(frozen=True)
class Slot:
    id: int
    med_id: int
    day: str  # YYYY-MM-DD
    sent_ts: float
    status: str  # pending | taken | missed
    followup_ts: float | None = None


@dataclass(frozen=True)
class Step:
    kind: str  # "remind" | "followup"
    med: Med | None = None
    slot: Slot | None = None


def scheduled(med: Med, day: datetime) -> datetime:
    h, m = med.time.split(":")
    return day.replace(hour=int(h), minute=int(m), second=0, microsecond=0)


def plan(
    meds: list[Med], slots: list[Slot], now: datetime, followup_minutes: int, grace_hours: float
) -> list[Step]:
    """Announce a med once per day from its time on (not when already `grace_hours` late); an unanswered slot
    gets exactly one follow-up `followup_minutes` after the announcement, then it is over."""
    steps: list[Step] = []
    today = f"{now:%Y-%m-%d}"
    seen = {(s.med_id, s.day) for s in slots}
    for med in meds:
        if not med.enabled or DAYS[now.weekday()] not in med.days or (med.id, today) in seen:
            continue
        at = scheduled(med, now)
        if at <= now < at + timedelta(hours=grace_hours):
            steps.append(Step("remind", med=med))
    for slot in slots:
        if slot.status == "pending" and slot.followup_ts is None:
            if now.timestamp() >= slot.sent_ts + followup_minutes * 60:
                steps.append(Step("followup", slot=slot))
    return steps


def _slots(med: Med, after: datetime, until: datetime | None = None):
    """The scheduled dose times of `med` after `after` (up to `until`, else ~2 years), in order."""
    day = after.replace(hour=0, minute=0, second=0, microsecond=0)
    end = until or after + timedelta(days=800)
    while day <= end:
        if DAYS[day.weekday()] in med.days:
            at = scheduled(med, day)
            if at > after and (until is None or at <= until):
                yield at
        day += timedelta(days=1)


def doses_between(med: Med, start: datetime, now: datetime) -> int:
    """Scheduled doses of `med` after `start` up to `now`."""
    return sum(1 for _ in _slots(med, start, now))


def runout(med: Med, now: datetime) -> date | None:
    """The day the supply no longer covers a dose: the count at `supply_day`, then dose by dose. It stays the
    same day once it has passed (`now` does not move it). None when not tracked or without a schedule."""
    if med.supply is None or not med.supply_day or not med.days or med.per_dose <= 0:
        return None
    left = med.supply
    for at in _slots(med, datetime.fromisoformat(med.supply_day), now + timedelta(days=800)):
        if left < med.per_dose - 1e-9:
            return at.date()
        left -= med.per_dose
    return None
