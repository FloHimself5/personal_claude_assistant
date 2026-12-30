"""Share points: a feature's storage shared by several instances (``shared:`` in ``instances.yaml``).

``shared: {kitchen: [alice, bob]}`` makes alice and bob use ``<root>/shared/kitchen/`` for the kitchen;
other instances keep their own ``data/``. Only the features in ``FEATURES`` can be shared."""

from __future__ import annotations

from pathlib import Path

from .home import jarvis_root
from .registry import load_shared

FEATURES = ("kitchen", "home", "messages", "ideas", "jokes", "expenses", "us", "contracts", "mealplan")
"""kitchen: ``kitchen.db``; home: smart home (Hue credentials under ``hue/``); messages: ``messages.db``
(messages between the members' Jarvis instances); ideas: one ``ideas.md`` that each member's
``workspace/plans/ideas.md`` links to; jokes: one ``jokes.db`` (inside jokes);
expenses: one ``expenses.db`` (shared ledger); us: one ``us.db`` (a couple: questions, dates, notes);
contracts: one ``contracts.db`` + ``docs/`` (merged from the members' own ``contracts.db`` on share);
mealplan: one ``mealplan.db`` (the household's week; merged the same way, needs a shared kitchen).

``car`` (one parking spot for all members) is gone: nobody's location is shared. An old entry in
``instances.yaml`` is ignored; parking/feature.py takes each person's own spots back out of that file."""


def feature_dir(feature: str, root: Path | None = None) -> Path:
    return (root or jarvis_root()) / "shared" / feature


def shared_dir(feature: str, instance: str, root: Path | None = None) -> Path | None:
    """``<root>/shared/<feature>/`` when ``instance`` is a member of that share point, else None."""
    try:
        members = load_shared(root).get(feature) or []
    except Exception:  # noqa: BLE001 - a broken registry must not stop the instance
        return None
    return feature_dir(feature, root) if instance in members else None


def members(feature: str, root: Path | None = None) -> list[str]:
    """Member instance names of a share point (empty when none or the registry is unreadable)."""
    try:
        return list(load_shared(root).get(feature) or [])
    except Exception:  # noqa: BLE001
        return []
