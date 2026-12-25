"""The machine's own battery, read from Linux sysfs (``/sys/class/power_supply``)."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

SYSFS = Path("/sys/class/power_supply")
ON_POWER = ("charging", "full", "not charging")


@dataclass(frozen=True)
class Power:
    draining: bool
    """The battery is being emptied."""
    mains: bool | None
    """The charger is connected; None = the machine does not say."""
    percent: int | None
    known: bool = True
    """False: the battery reports no usable status right now."""

    @property
    def on_battery(self) -> bool:
        return self.draining and not self.mains


def _text(p: Path) -> str:
    try:
        return p.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:  # missing, or the driver has no value right now
        return ""


def _number(p: Path) -> float | None:
    try:
        return float(_text(p))
    except ValueError:
        return None


def _percent(d: Path) -> float | None:
    if (c := _number(d / "capacity")) is not None:
        return c
    for unit in ("energy", "charge"):
        now, full = _number(d / f"{unit}_now"), _number(d / f"{unit}_full")
        if now is not None and full:
            return 100 * now / full
    return None


def read_power(root: Path = SYSFS) -> Power | None:
    """None on a machine without a battery of its own. Batteries of mice and game controllers
    (``scope`` = Device) do not count, nor do USB-C ports: some report "online" while they give power away."""
    try:
        dirs = sorted(root.iterdir())
    except OSError:
        return None
    states: list[str] = []
    percents: list[float] = []
    mains: list[bool] = []
    for d in dirs:
        kind = _text(d / "type").lower()
        if kind == "mains":
            if (online := _number(d / "online")) is not None:
                mains.append(online > 0)
        elif kind == "battery":
            if _text(d / "scope").lower() == "device" or _text(d / "present") == "0":
                continue
            states.append(_text(d / "status").lower())
            if (p := _percent(d)) is not None:
                percents.append(p)
    if not states:
        return None
    draining = "discharging" in states
    return Power(
        draining=draining,
        mains=any(mains) if mains else None,
        percent=round(sum(percents) / len(percents)) if percents else None,
        known=draining or any(s in ON_POWER for s in states),
    )
