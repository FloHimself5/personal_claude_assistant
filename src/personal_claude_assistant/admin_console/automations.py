"""Automation (autonomy) management in the console: per-person kinds with level / cap / hints, the compare
matrix, the combined "Jarvis did" feed and the needs-attention lines.

Another instance's policy is rebuilt from its ``config.yaml`` plus its admin overlay (the overlay wins), its
done log is opened read-only (``autonomy.db``). Only kind names, levels, states, times and the already
content-free titles are read; payloads and undo data are never put into the result. A change is written to
the overlay and applies at that instance's next restart."""

from __future__ import annotations

import logging
import re
import sqlite3
import time
from pathlib import Path
from typing import Any

import yaml

from ..core.autonomy import LEVELS, Policy, get_kind, kinds, rank
from ..core.donelog import STATES, DoneLog
from ..core.feature_labels import feature_label
from ..instances import overrides
from ..instances.home import instance_dir
from ..smarthome.automations import OFF_KIND, ON_KIND
from ..util.db import read_only_uri

log = logging.getLogger(__name__)

LEVELS_KEY = "autonomy.levels"
KILL_KEY = "autonomy.kill_switch"
LEVEL_NAMES = {"off": "Off", "ask": "Ask me first", "tell": "Do it and tell", "silent": "Do it quietly"}
LOCATION_KINDS = frozenset({ON_KIND, OFF_KIND})
"""They run when a person comes home or leaves; when they ran is not shown, it would tell where they are."""
STALE_ASK = 24 * 3600.0
_KIND = re.compile(r"[a-z][a-z0-9_]{0,40}\.[a-z0-9_]{1,60}")


def kind_label(name: str) -> str:
    k = get_kind(name)
    feature, _, action = name.partition(".")
    title = (k.title if k else "") or action.replace("_", " ")
    return f"{feature_label(feature)}: {title}"


def level_choices(name: str) -> list[str]:
    """The levels a change may pick for a kind: up to its cap; unknown kinds (not loaded in the console's
    process) only off/ask; none for a hard-never kind."""
    k = get_kind(name)
    cap = k.cap if k else "ask"
    return [lv for lv in LEVELS if rank(lv) <= rank(cap)] if cap != "off" else []


def check_change(name: str, level: str, levels: dict[str, str]) -> None:
    """ValueError when this kind cannot be set to this level from the console."""
    if level not in LEVELS:
        raise ValueError(f"level must be one of {', '.join(LEVELS)}")
    k = get_kind(name)
    if k is None and not (_KIND.fullmatch(name) and (name in levels or level in ("off", "ask"))):
        raise ValueError(f"unknown action kind {name!r}")
    if k is not None and k.cap == "off" and level != "off":
        raise ValueError(f"{name} is locked off (it touches {', '.join(k.never) or 'a hard-never area'})")
    if level != "off" and level not in level_choices(name):
        cap = k.cap if k else "ask"
        raise ValueError(f"{name} can go up to {cap!r} only")


def open_log(base: Path) -> DoneLog | None:
    """The instance's done log, read-only (None when it has none yet)."""
    p = base / "data" / "autonomy.db"
    if not p.is_file():
        return None
    try:
        db = sqlite3.connect(read_only_uri(p), uri=True, check_same_thread=False, timeout=2)
        db.execute("SELECT 1 FROM done LIMIT 1")
    except sqlite3.Error:
        return None
    dl = DoneLog.__new__(DoneLog)  # reuse the read methods; never creates or writes the file
    dl.clock, dl.audit, dl._db = time.time, None, db
    return dl


def _config_part(base: Path) -> dict[str, Any]:
    try:
        raw = yaml.safe_load((base / "config.yaml").read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError):
        return {}
    part = raw.get("autonomy") if isinstance(raw, dict) else None
    return part if isinstance(part, dict) else {}


def config_levels(base: Path) -> dict[str, str]:
    raw = _config_part(base).get("levels")
    return {str(k): str(v) for k, v in raw.items() if v in LEVELS} if isinstance(raw, dict) else {}


def overlay_of(row: dict[str, Any], base: Path) -> dict[str, Any]:
    """The overlay as the instance reports it; its file when it does not (down)."""
    ctl = (row.get("summary") or {}).get("control")
    if isinstance(ctl, dict) and isinstance(ctl.get("overrides"), dict):
        return ctl["overrides"]
    return overrides.load(base)


def effective_levels(row: dict[str, Any], base: Path) -> tuple[dict[str, str], bool]:
    """(levels after the next restart, kill switch): the overlay's value replaces the config file's."""
    over, cfg = overlay_of(row, base), _config_part(base)
    raw = over[LEVELS_KEY] if LEVELS_KEY in over else cfg.get("levels")
    levels = {str(k): str(v) for k, v in raw.items() if v in LEVELS} if isinstance(raw, dict) else {}
    kill = over[KILL_KEY] if KILL_KEY in over else cfg.get("kill_switch", False)
    return levels, bool(kill)


def _kind_row(
    name: str, pol: Policy, last: dict[str, Any] | None, over_levels: dict[str, str]
) -> dict[str, Any]:
    k = get_kind(name)
    d: dict[str, Any] = {
        "name": name, "label": kind_label(name), "known": k is not None,
        "choices": level_choices(name), "overridden": name in over_levels,
        "hidden": name in LOCATION_KINDS,
        "last": None if last is None or name in LOCATION_KINDS else {
                                           "at": last["created"], "state": last["state"],
                                           "title": last["title"]},
    }  # fmt: skip
    if k is None:
        return {**d, "level": pol.configured(name) or "–", "cap": "ask", "locked": False, "lowered": False,
                "suggest": False, "never": [], "default": "–"}  # fmt: skip
    return {**d, "level": pol.level_of(name), "cap": k.cap, "locked": k.cap == "off",
            "lowered": pol.adaptive_drop(name) and pol.base_level(name) != "off",
            "suggest": pol.suggest_raise(name), "never": k.never, "default": k.default_level}  # fmt: skip


def person_kinds(name: str, row: dict[str, Any], root: Path | None) -> dict[str, Any]:
    base = instance_dir(name, root)
    levels, kill = effective_levels(row, base)
    dl = open_log(base)
    try:
        pol = Policy(levels=levels, kill_switch=kill, log=dl)
        last: dict[str, dict[str, Any]] = {}
        for r in dl.recent(500) if dl else []:
            last.setdefault(r["kind"], r)
        over = overlay_of(row, base).get(LEVELS_KEY) or {}
        names = [k.name for k in kinds()]
        names += sorted({n for n in (*levels, *last) if n not in names and _KIND.fullmatch(n)})
        out = [_kind_row(n, pol, last.get(n), over) for n in names]
    finally:
        if dl is not None:
            dl._db.close()
    out.sort(key=lambda r: r["label"].lower())
    return {"kinds": out, "kill": kill, "kill_set": KILL_KEY in overlay_of(row, base),
            "level_names": LEVEL_NAMES}  # fmt: skip


def matrix(rows: list[dict[str, Any]], root: Path | None) -> dict[str, Any]:
    per = {str(r.get("name")): person_kinds(str(r.get("name")), r, root) for r in rows}
    names = sorted({k["name"] for p in per.values() for k in p["kinds"]}, key=kind_label)
    table = []
    for n in names:
        cells = []
        for r in rows:
            k = next((x for x in per[str(r.get("name"))]["kinds"] if x["name"] == n), None)
            cells.append(k)
        table.append({"name": n, "label": kind_label(n), "cells": cells})
    people = [{"name": str(r.get("name")), "kill": per[str(r.get("name"))]["kill"]} for r in rows]
    return {"people": people, "rows": table, "level_names": LEVEL_NAMES}


def feed(
    rows: list[dict[str, Any]],
    root: Path | None,
    person: str = "",
    kind: str = "",
    state: str = "",
    limit: int = 100,
) -> dict[str, Any]:
    """Done-log rows of every instance, newest first (kind, level, title, state, time: nothing else;
    without `LOCATION_KINDS`)."""
    items: list[dict[str, Any]] = []
    seen: set[str] = set()
    for r in rows:
        n = str(r.get("name"))
        try:
            dl = open_log(instance_dir(n, root))
        except ValueError:
            continue
        if dl is None:
            continue
        try:
            for x in dl.recent(200):
                if x["kind"] in LOCATION_KINDS:
                    continue
                seen.add(x["kind"])
                if (
                    (person and n != person)
                    or (kind and x["kind"] != kind)
                    or (state and x["state"] != state)
                ):
                    continue
                items.append({"person": n, "kind": x["kind"], "label": kind_label(x["kind"]),
                              "level": x["level"], "title": x["title"], "state": x["state"],
                              "at": x["created"]})  # fmt: skip
        finally:
            dl._db.close()
    items.sort(key=lambda i: i["at"], reverse=True)
    return {"items": items[: max(1, min(limit, 500))], "kinds": sorted(seen, key=kind_label),
            "labels": {k: kind_label(k) for k in seen}, "states": list(STATES),
            "people": [str(r.get("name")) for r in rows]}  # fmt: skip


def attention(
    rows: list[dict[str, Any]], root: Path | None, now: float | None = None
) -> list[dict[str, Any]]:
    """Asks waiting for more than 24 h, and kinds that lowered themselves (undone 3 times in 14 days)."""
    now = time.time() if now is None else now
    out: list[dict[str, Any]] = []
    for r in rows:
        n = str(r.get("name"))
        href = f"/admin/people/{n}/automations"
        try:
            base = instance_dir(n, root)
            dl = open_log(base)
            if dl is None:
                continue
            try:
                stale = [p for p in dl.pending() if now - p["created"] > STALE_ASK]
                levels, kill = effective_levels(r, base)
                pol = Policy(levels=levels, kill_switch=kill, log=dl, clock=lambda: now)
                dropped = [
                    k.name for k in kinds() if pol.adaptive_drop(k.name) and pol.base_level(k.name) != "off"
                ]
            finally:
                dl._db.close()
        except (ValueError, OSError, sqlite3.Error):
            log.exception("automations: attention check failed for %s", n)
            continue
        if stale:
            s = "s" if len(stale) != 1 else ""
            out.append({"name": n, "line": f"{len(stale)} automation ask{s} waiting for more than a day",
                        "href": href, "go": "Open automations", "tone": "warn"})  # fmt: skip
        for k in dropped:
            out.append({"name": n, "line": f"“{kind_label(k)}” lowered itself after being undone",
                        "href": href, "go": "Open automations", "tone": "warn"})  # fmt: skip
    return out


def pending_items(row: dict[str, Any]) -> list[dict[str, Any]]:
    """Overlay entries that wait for the instance's restart (shown in the person's apply bar)."""
    ctl = (row.get("summary") or {}).get("control")
    if not isinstance(ctl, dict) or not ctl.get("restart_needed"):
        return []
    over = ctl.get("overrides") or {}
    out = []
    for k, lv in sorted((over.get(LEVELS_KEY) or {}).items()):
        out.append({"key": f"{LEVELS_KEY}:{k}", "label": f"Automation “{kind_label(k)}”",
                    "to": LEVEL_NAMES.get(lv, lv), "kind": "autolevel", "akind": k})  # fmt: skip
    if KILL_KEY in over:
        out.append({"key": KILL_KEY, "label": "Automations kill switch",
                    "to": "on" if over[KILL_KEY] else "off", "kind": "perm"})  # fmt: skip
    return out
