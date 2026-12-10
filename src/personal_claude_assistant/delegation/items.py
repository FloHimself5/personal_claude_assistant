"""Report items -> decision cards: filter (``fit>=7``), templates (``{company} — {role}``), button goals."""

from __future__ import annotations

import re
import string
from dataclasses import dataclass, field

from ..core.interfaces import Card, CardButton
from .registry import ItemAction, ItemActions

_COND = re.compile(r"\s*([\w-]+)\s*(>=|<=|!=|==|=|>|<)\s*(.*?)\s*$")
_EMPTY = {"", "-", "none", "n/a", "?"}
LATER_ACK = "Saved for later"


def _num(v: str) -> float | None:
    try:
        return float(v.strip().replace(",", "."))
    except ValueError:
        return None


def _check(item: dict[str, str], cond: str) -> bool:
    m = _COND.match(cond)
    if m is None:
        raise ValueError(f"Invalid item filter condition {cond!r}: use key>=7, key=value, …")
    key, op, want = m.group(1).lower(), m.group(2), m.group(3).strip("\"'")
    have = item.get(key)
    if have is None:
        return op == "!="
    a, b = _num(have), _num(want)
    if a is not None and b is not None:
        x, y = a, b
    elif op in ("=", "==", "!="):
        x, y = have.strip().lower(), want.lower()  # type: ignore[assignment]
    else:
        return False
    return {
        ">=": x >= y,
        "<=": x <= y,
        ">": x > y,
        "<": x < y,
        "=": x == y,
        "==": x == y,
        "!=": x != y,
    }[op]


def matches(item: dict[str, str], expr: str | None) -> bool:
    """Conditions joined with ``and`` or ``,`` must all hold; a missing key fails (except ``!=``)."""
    if not expr or not expr.strip():
        return True
    return all(_check(item, c) for c in re.split(r",|\band\b", expr) if c.strip())


def _keys(template: str) -> list[str]:
    return [f for _, f, _, _ in string.Formatter().parse(template) if f]


def render(template: str, item: dict[str, str]) -> str:
    """Fill ``{key}`` from the item (missing keys become empty); trims dangling separators."""
    vals = {k: item.get(k.lower(), "") for k in _keys(template)}
    for k, v in vals.items():
        if v.strip().lower() in _EMPTY:
            vals[k] = ""
    try:
        text = template.format_map(vals)
    except (ValueError, IndexError, KeyError):
        return template
    text = re.sub(r"(\s*[·|—–-]\s*){2,}", " · ", text)
    return text.strip(" ·|—–-\t")


def goal_for(action: ItemAction, item: dict[str, str]) -> str | None:
    """The action's task for this item; None when a key the goal needs is missing (no button then)."""
    if not action.goal:
        return None
    if any(item.get(k.lower(), "").strip().lower() in _EMPTY for k in _keys(action.goal)):
        return None
    return action.goal.format_map({k: item[k.lower()] for k in _keys(action.goal)})


def available(cfg: ItemActions, item: dict[str, str]) -> list[ItemAction]:
    """Actions usable for this item: acknowledge-only ones and those whose goal can be filled."""
    return [a for a in cfg.actions if not a.goal or goal_for(a, item) is not None]


def ack_text(action: ItemAction) -> str:
    return action.ack or (f"✓ {action.label}" if action.goal else LATER_ACK)


@dataclass
class Selection:
    shown: list[dict[str, str]] = field(default_factory=list)
    extra: list[dict[str, str]] = field(default_factory=list)
    """Matching items beyond the card cap."""
    filtered_out: int = 0


def select(cfg: ItemActions, items: list[dict[str, str]]) -> Selection:
    try:
        hits = [i for i in items if matches(i, cfg.item_filter)]
    except ValueError:
        hits = list(items)
    return Selection(hits[: cfg.max_cards], hits[cfg.max_cards :], len(items) - len(hits))


def item_card(cfg: ItemActions, item: dict[str, str], footer: str, chosen: str = "") -> Card:
    """One item: title, lines as subtitle, one button per available action (none once `chosen`)."""
    lines = [x for t in cfg.item_lines if (x := render(t, item))]
    if chosen:
        lines.append(f"**{chosen}**")
    buttons = [] if chosen else [CardButton(a.label) for a in available(cfg, item)]
    return Card(
        title=render(cfg.item_title, item) or "Item",
        subtitle="\n".join(lines),
        accent="ok" if chosen else "default",
        buttons=buttons,
        footer=footer,
    )


def item_note(cfg: ItemActions, sel: Selection) -> str:
    """Addition to the relay note for Jarvis."""
    parts = [f"{len(sel.shown)} item(s) are shown as separate cards with decision buttons below your reply"]
    if sel.extra:
        names = "; ".join(render(cfg.item_title, i) for i in sel.extra[:10])
        parts.append(
            f"{len(sel.extra)} more matching not shown as cards: {names} — mention them in one sentence"
        )
    if sel.filtered_out:
        parts.append(f"{sel.filtered_out} below the filter ({cfg.item_filter}), only counted")
    return "items: " + "; ".join(parts) + ". Do not repeat the shown items."
