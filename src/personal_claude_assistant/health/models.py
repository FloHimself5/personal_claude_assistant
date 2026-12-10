"""Provider-neutral daily health summary."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass
class Workout:
    start_ts: int
    """Epoch seconds."""
    kind: str
    minutes: int
    distance_m: int | None = None
    kcal: int | None = None
    avg_hr: int | None = None


@dataclass
class DaySummary:
    date: str
    """YYYY-MM-DD. Sleep belongs to the night that ended on this day's morning."""
    steps: int | None = None
    distance_m: int | None = None
    kcal: int | None = None
    sleep_min: int | None = None
    deep_min: int | None = None
    light_min: int | None = None
    rem_min: int | None = None
    awake_min: int | None = None
    bed_ts: int | None = None
    """Epoch seconds."""
    wake_ts: int | None = None
    resting_hr: int | None = None
    stress_avg: int | None = None
    spo2: int | None = None
    pai: int | None = None
    avg_hr: int | None = None
    max_hr: int | None = None
    weight_kg: float | None = None
    workouts: list[Workout] = field(default_factory=list)

    @property
    def empty(self) -> bool:
        return not (self.steps or self.sleep_min or self.resting_hr or self.workouts)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> DaySummary:
        d = dict(d)
        d["workouts"] = [Workout(**w) for w in d.get("workouts") or []]
        known = cls.__dataclass_fields__
        return cls(**{k: v for k, v in d.items() if k in known})
