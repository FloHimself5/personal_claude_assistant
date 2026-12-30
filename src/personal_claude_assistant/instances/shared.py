"""Share points: a feature's storage shared by several instances (``shared:`` in ``instances.yaml``).

``shared: {kitchen: [alice, bob]}`` makes alice and bob use ``<root>/shared/kitchen/`` for the kitchen;
other instances keep their own ``data/``. Only the features in ``FEATURES`` can be shared."""

from __future__ import annotations

from pathlib import Path

from .home import jarvis_root
from .household import SHARES
from .registry import load, load_shared

FEATURES = (
    "kitchen",
    "home",
    "messages",
    "ideas",
    "jokes",
    "expenses",
    "us",
    "contracts",
    "mealplan",
    "wall",
    "ring",
)
"""kitchen: ``kitchen.db``; home: smart home (Hue credentials under ``hue/``); messages: ``messages.db``
(messages between the members' Jarvis instances); ideas: one ``ideas.md`` that each member's
``workspace/plans/ideas.md`` links to; jokes: one ``jokes.db`` (inside jokes);
expenses: one ``expenses.db`` (shared ledger); us: one ``us.db`` (a couple: questions, dates, notes);
contracts: one ``contracts.db`` + ``docs/`` (merged from the members' own ``contracts.db`` on share);
mealplan: one ``mealplan.db`` (the household's week; merged the same way, needs a shared kitchen);
wall: each person's due to-dos for the household's display (todos/wall.py), read only by a household instance;
ring: the household's display asks a person's Jarvis to ring that person's phone (findphone/kiosk_ring.py).

``car`` (one parking spot for all members) is gone: nobody's location is shared. An old entry in
``instances.yaml`` is ignored; parking/feature.py takes each person's own spots back out of that file."""


def feature_dir(feature: str, root: Path | None = None) -> Path:
    return (root or jarvis_root()) / "shared" / feature


def shared_dir(feature: str, instance: str, root: Path | None = None) -> Path | None:
    """``<root>/shared/<feature>/`` when ``instance`` is a member of that share point, else None."""
    try:
        names = _members(feature, root)
    except Exception:  # noqa: BLE001 - a broken registry must not stop the instance
        return None
    return feature_dir(feature, root) if instance in names else None


def _members(feature: str, root: Path | None) -> list[str]:
    """A household instance is nobody: it never counts as a member of what people share with each other."""
    names = load_shared(root).get(feature) or []
    if feature in SHARES:
        return list(names)
    nobody = {i.name for i in load(root) if i.household}
    return [n for n in names if n not in nobody]


def members(feature: str, root: Path | None = None) -> list[str]:
    """Member instance names of a share point (empty when none or the registry is unreadable)."""
    try:
        return _members(feature, root)
    except Exception:  # noqa: BLE001
        return []
