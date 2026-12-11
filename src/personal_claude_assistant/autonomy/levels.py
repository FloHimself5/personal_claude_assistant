"""Reading and changing autonomy levels: this instance live (+ its admin overlay, so the change survives a
restart), another instance through its overlay only (admin only; applies at its next restart)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ..core.autonomy import LEVELS, Policy, kinds
from ..instances import overrides

LEVELS_KEY = "autonomy.levels"
KILL_KEY = "autonomy.kill_switch"


class LevelError(ValueError):
    def __init__(self, status: int, text: str) -> None:
        super().__init__(text)
        self.status = status


def payload(policy: Policy, instance: str, live: bool = True) -> dict[str, Any]:
    return {
        "instance": instance,
        "live": live,
        "enabled": policy.enabled,
        "kill_switch": policy.kill_switch,
        "levels_allowed": list(LEVELS),
        "kinds": [policy.describe(k.name) for k in kinds()],
        # plain label per kind (the kind's title), so a client never has to show the dotted name
        "labels": {k.name: k.title or k.name for k in kinds()},
    }


def other_dir(name: str, root: Path | None = None) -> Path:
    from ..instances.home import instance_dir
    from ..instances.registry import find

    try:
        d = instance_dir(name, root)
    except ValueError as e:
        raise LevelError(400, str(e)) from e
    if find(name, root) is None or not d.is_dir():
        raise LevelError(404, "unknown instance")
    return d


def other_policy(base: Path) -> Policy:
    o = overrides.load(base)
    return Policy(levels=dict(o.get(LEVELS_KEY) or {}), kill_switch=bool(o.get(KILL_KEY, False)))


def _clean(data: dict[str, Any]) -> tuple[dict[str, str], bool | None]:
    levels = data.get("levels") or {}
    try:
        levels = overrides.check(LEVELS_KEY, levels)
    except ValueError as e:
        raise LevelError(400, str(e)) from e
    kill = data.get("kill_switch")
    if kill is not None and not isinstance(kill, bool):
        raise LevelError(400, "kill_switch must be true or false")
    return levels, kill


def apply(policy: Policy, base: Path, data: dict[str, Any], persist: bool = True) -> None:
    """Own instance: change the live policy and write the overlay (only the changed keys; config.yaml stays
    as it is). A level ``null`` removes the override."""
    raw = data.get("levels") or {}
    if not isinstance(raw, dict):
        raise LevelError(400, "levels must be a map of kind -> level")
    removed = [k for k, v in raw.items() if v is None]
    levels, kill = _clean({**data, "levels": {k: v for k, v in raw.items() if v is not None}})

    def merged(old: dict[str, str]) -> dict[str, str]:
        return {k: v for k, v in {**old, **levels}.items() if k not in removed}

    policy.levels = merged(policy.levels)
    if kill is not None:
        policy.kill_switch = kill
    if persist:
        ov = merged(dict(overrides.load(base).get(LEVELS_KEY) or {}))
        changes: dict[str, Any] = {LEVELS_KEY: ov} if ov else {}
        if kill is not None:
            changes[KILL_KEY] = kill
        overrides.set_values(base, changes, remove=() if ov else (LEVELS_KEY,))


def apply_other(base: Path, data: dict[str, Any]) -> Policy:
    pol = other_policy(base)
    apply(pol, base, data)
    return pol
