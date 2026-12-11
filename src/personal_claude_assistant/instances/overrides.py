"""``admin.overrides.yaml`` in an instance's folder: the admin console's per-instance changes (feature on/off,
permissions), merged over ``config.yaml`` by ``config.load_settings``. The file is written only through
``set_values`` (allow-listed keys, checked values), so the console can never touch secrets, paths or the
network setup. Changes apply at the next restart; ``restart_needed`` compares the file with what the running
process loaded.

    # Written by the Jarvis admin console; merged over config.yaml at start. Remove a line to undo it.
    calendar.enabled: false
    agent.user_models: [haiku]
    delegation.max_concurrent: 1
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
from pathlib import Path
from typing import Any

import yaml

log = logging.getLogger(__name__)

FILE_NAME = "admin.overrides.yaml"
HEADER = (
    "# Written by the Jarvis admin console; merged over config.yaml at start. Remove a line to undo it.\n"
)
LOCKED_FEATURES = frozenset({"dashboard", "admin_console", "instance"})
"""Never switched from the console: turning them off would cut the console itself off."""
PERMISSIONS = ("agent.user_models", "delegation.user_enabled_tools", "agent.daily_budget_usd",
               "delegation.max_concurrent", "autonomy.kill_switch", "autonomy.levels")  # fmt: skip
"""The permission keys the console may set (besides ``<feature>.enabled``)."""
_NAME = re.compile(r"[a-z][a-z0-9_]{0,40}")
_GLOB = re.compile(r"[A-Za-z0-9_*?.\-\[\]]{1,80}")
MAX_LIST = 30


def path_of(base_dir: Path) -> Path:
    return Path(base_dir) / FILE_NAME


def feature_key(key: str) -> str | None:
    """The feature of ``<section>.enabled`` / ``plugins.<name>.enabled`` (None for any other key)."""
    parts = key.split(".")
    if len(parts) == 2 and parts[1] == "enabled" and _NAME.fullmatch(parts[0]):
        return None if parts[0] in LOCKED_FEATURES or parts[0] == "plugins" else parts[0]
    if len(parts) == 3 and parts[0] == "plugins" and parts[2] == "enabled" and _NAME.fullmatch(parts[1]):
        return f"plugins.{parts[1]}"
    return None


def check(key: str, value: Any) -> Any:
    """The cleaned value for an allowed key; ValueError for anything else (unknown key, wrong type)."""
    if feature_key(key) is not None:
        if not isinstance(value, bool):
            raise ValueError(f"{key} must be true or false")
        return value
    if key == "agent.user_models":
        items = _str_list(value, key)
        if not all(_NAME.fullmatch(m) for m in items):
            raise ValueError("model aliases are short lowercase names (haiku, sonnet, …)")
        return items
    if key == "delegation.user_enabled_tools":
        items = _str_list(value, key)
        if not all(_GLOB.fullmatch(t) for t in items):
            raise ValueError("tool patterns are names or globs like mcp__github__*")
        return items
    if key == "agent.daily_budget_usd":
        if value is None:
            return None
        if isinstance(value, bool) or not isinstance(value, int | float) or not 0 <= value <= 1000:
            raise ValueError("daily budget is a number of dollars (0-1000) or none")
        return round(float(value), 2)
    if key == "delegation.max_concurrent":
        if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 10:
            raise ValueError("max concurrent jobs is a whole number 0-10")
        return value
    if key == "autonomy.kill_switch":
        if not isinstance(value, bool):
            raise ValueError("kill switch must be true or false")
        return value
    if key == "autonomy.levels":
        return _levels(value)
    if key == "smarthome.aliases":
        return _aliases(value)
    from ..usersettings.catalog import check_overlay  # user settings changed from chat (usersettings/)

    return check_overlay(key, value)


_KIND = re.compile(r"[a-z][a-z0-9_]{0,40}\.[a-z0-9_*?]{1,60}|[a-z][a-z0-9_]{0,40}\.\*")
LEVELS = ("off", "ask", "tell", "silent")


def _levels(value: Any) -> dict[str, str]:
    """``autonomy.levels``: {kind or glob: off|ask|tell|silent} (caps are applied at run time)."""
    if not isinstance(value, dict) or len(value) > 200:
        raise ValueError("autonomy.levels must be a map of kind -> level")
    out: dict[str, str] = {}
    for k, v in value.items():
        if not isinstance(k, str) or not _KIND.fullmatch(k):
            raise ValueError(f"unknown action kind {k!r}")
        if v not in LEVELS:
            raise ValueError(f"level of {k} must be one of {', '.join(LEVELS)}")
        out[k] = v
    return out


def _aliases(value: Any) -> dict[str, list[str]]:
    """``smarthome.aliases``: {group name: [light or room names]}."""
    if not isinstance(value, dict) or len(value) > MAX_LIST:
        raise ValueError("smarthome.aliases must be a map of name -> light names")
    out: dict[str, list[str]] = {}
    for k, v in value.items():
        name = str(k).strip()
        if not name or len(name) > 60:
            raise ValueError("an alias needs a name (up to 60 characters)")
        members = _str_list(v, f"smarthome.aliases.{name}")
        if not members or any(len(m) > 80 for m in members):
            raise ValueError(f"alias {name!r} needs at least one light or room name")
        out[name] = members
    return out


def _str_list(value: Any, key: str) -> list[str]:
    if not isinstance(value, list) or len(value) > MAX_LIST or not all(isinstance(v, str) for v in value):
        raise ValueError(f"{key} must be a list of names")
    out: list[str] = []
    for v in (v.strip() for v in value):
        if v and v not in out:
            out.append(v)
    return out


def load(base_dir: Path) -> dict[str, Any]:
    """The overrides as ``{dotted key: value}``; unreadable or invalid entries are dropped (logged)."""
    p = path_of(base_dir)
    if not p.exists():
        return {}
    try:
        raw = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError):
        log.warning("%s unreadable; ignored", p.name)
        return {}
    out: dict[str, Any] = {}
    for key, value in raw.items() if isinstance(raw, dict) else []:
        try:
            out[str(key)] = check(str(key), value)
        except ValueError as e:
            log.warning("%s: %s ignored (%s)", p.name, key, e)
    return out


def digest(values: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(values, sort_keys=True).encode()).hexdigest()[:16]


def merge(raw: dict[str, Any], values: dict[str, Any]) -> dict[str, Any]:
    """``raw`` (the parsed config.yaml) with the overrides set; the input is not changed."""
    out = json.loads(json.dumps(raw, default=str)) if raw else {}
    for key, value in values.items():
        node = out
        *parents, leaf = key.split(".")
        for part in parents:
            nxt = node.get(part)
            if not isinstance(nxt, dict):
                nxt = node[part] = {}
            node = nxt
        node[leaf] = value
    return out


def set_values(base_dir: Path, changes: dict[str, Any], remove: tuple[str, ...] = ()) -> dict[str, Any]:
    """Set (checked) and remove keys; writes the file atomically and returns the new overrides."""
    values = load(base_dir)
    for key, value in changes.items():
        values[key] = check(key, value)
    for key in remove:
        values.pop(key, None)
    p = path_of(base_dir)
    if not values:
        p.unlink(missing_ok=True)
        return {}
    tmp = p.with_suffix(".tmp")
    tmp.write_text(HEADER + yaml.safe_dump(values, sort_keys=True), encoding="utf-8")
    os.replace(tmp, p)
    return values
