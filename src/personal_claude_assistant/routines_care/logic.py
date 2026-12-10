"""Pure scheduling for care reminders: what to announce, who gets the one follow-up."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


@dataclass(frozen=True)
class Med:
    id: int
    text: str
    time: str  # "HH:MM"
    days: tuple[str, ...]  # weekday keys; all seven = daily
    enabled: bool = True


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
