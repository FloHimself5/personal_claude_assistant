"""Report items -> decision cards: filter (``fit>=7``), templates (``{company} — {role}``), button goals."""

from __future__ import annotations

import re
import string
from dataclasses import dataclass, field

from ..core.interfaces import SAY_PREFIX, Card, CardButton, CardRow
from .registry import ItemAction, ItemActions

_COND = re.compile(r"\s*([\w-]+)\s*(>=|<=|!=|==|!~|~|=|>|<)\s*(.*?)\s*$")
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
        raise ValueError(f"Invalid item filter condition {cond!r}: use key>=7, key=value, key~text, …")
    key, op, want = m.group(1).lower(), m.group(2), m.group(3).strip("\"'")
    have = item.get(key)
    if have is None:
        return op in ("!=", "!~")
    if op in ("~", "!~"):  # contains (case-insensitive)
        return (want.lower() in have.lower()) == (op == "~")
    if op in ("=", "==", "!=") and "|" in want:  # alternatives: kind==invite|question
        hit = have.strip().lower() in {w.strip().lower() for w in want.split("|")}
        return hit != (op == "!=")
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


def fill(template: str | None, item: dict[str, str]) -> str | None:
    """`template` with the item's keys; None when a key it needs is missing or empty."""
    if not template:
        return None
    if any(item.get(k.lower(), "").strip().lower() in _EMPTY for k in _keys(template)):
        return None
    try:
        return template.format_map({k: item[k.lower()] for k in _keys(template)})
    except (ValueError, IndexError, KeyError):
        return None


def goal_for(action: ItemAction, item: dict[str, str]) -> str | None:
    """The action's task for this item; None when a key the goal needs is missing (no button then)."""
    return fill(action.goal, item)


def _applies(action: ItemAction, item: dict[str, str]) -> bool:
    try:
        return matches(item, action.filter)
    except ValueError:
        return False


def available(cfg: ItemActions, item: dict[str, str]) -> list[ItemAction]:
    """Actions usable for this item: those passing their own filter that only acknowledge or whose
    goal / say text can be filled."""
    out = []
    for a in cfg.actions:
        if not _applies(a, item):
            continue
        if a.say:
            if fill(a.say, item) is not None:
                out.append(a)
        elif not a.goal or goal_for(a, item) is not None:
            out.append(a)
    return out


def auto_actions(cfg: ItemActions, item: dict[str, str]) -> list[ItemAction]:
    """Actions that start by themselves for this item (need a fillable goal)."""
    return [a for a in available(cfg, item) if a.auto and goal_for(a, item) is not None]


def button_for(action: ItemAction, item: dict[str, str]) -> CardButton:
    say = fill(action.say, item) if action.say else None
    return CardButton(action.label, SAY_PREFIX + say) if say else CardButton(action.label)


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


def select_all(sets: list[ItemActions], items: list[dict[str, str]]) -> list[tuple[ItemActions, Selection]]:
    """Each item goes to the first set whose filter it matches; one Selection per set that got items.
    One set behaves like `select` (its non-matching items are counted as filtered out)."""
    if len(sets) == 1:
        sel = select(sets[0], items)
        return [(sets[0], sel)] if sel.shown or sel.filtered_out else []
    buckets: list[list[dict[str, str]]] = [[] for _ in sets]
    for item in items:
        for i, cfg in enumerate(sets):
            try:
                hit = matches(item, cfg.item_filter)
            except ValueError:
                hit = False
            if hit:
                buckets[i].append(item)
                break
    return [
        (cfg, Selection(b[: cfg.max_cards], b[cfg.max_cards :], 0))
        for cfg, b in zip(sets, buckets, strict=True)
        if b
    ]


def item_card(
    cfg: ItemActions, item: dict[str, str], footer: str, chosen: str = "", started: list[str] | None = None
) -> Card:
    """One item: title, lines as subtitle, one button per available non-auto action (none once
    `chosen`); `started` lists the actions that started automatically."""
    lines = [x for t in cfg.item_lines if (x := render(t, item))]
    if started:
        lines.append("started automatically: " + "; ".join(started))
    if chosen:
        lines.append(f"**{chosen}**")
    buttons = [] if chosen else [button_for(a, item) for a in available(cfg, item) if not a.auto]
    return Card(
        title=render(cfg.item_title, item) or "Item",
        subtitle="\n".join(lines),
        accent="ok" if chosen else "default",
        buttons=buttons,
        footer=footer,
    )


def item_row(
    cfg: ItemActions, item: dict[str, str], buttons: list[CardButton], started: list[str] | None = None
) -> CardRow:
    """One item as a decision row of a report card: title, its lines as the meta line, buttons."""
    lines = [x for t in cfg.item_lines if (x := render(t, item))]
    if started:
        lines.append("started automatically: " + "; ".join(started))
    return CardRow(render(cfg.item_title, item) or "Item", " · ".join(lines), buttons)


SHOWN = "shown as decision rows with buttons in the card under your reply"


def item_note(cfg: ItemActions, sel: Selection) -> str:
    """Addition to the relay note for Jarvis."""
    parts = [f"{len(sel.shown)} item(s) are {SHOWN}"]
    if sel.extra:
        names = "; ".join(render(cfg.item_title, i) for i in sel.extra[:10])
        parts.append(f"{len(sel.extra)} more matching not shown: {names} — mention them in one sentence")
    if sel.filtered_out:
        parts.append(f"{sel.filtered_out} below the filter ({cfg.item_filter}), only counted")
    return "items: " + "; ".join(parts) + ". Do not repeat the shown items."


def items_note(groups: list[tuple[ItemActions, Selection]]) -> str:
    """Relay note for one or several item sets."""
    if len(groups) == 1:
        return item_note(*groups[0])
    shown = sum(len(s.shown) for _, s in groups)
    parts = [f"{shown} item(s) are {SHOWN}"]
    extra = [i for cfg, s in groups for i in ((cfg, x) for x in s.extra)]
    if extra:
        names = "; ".join(render(cfg.item_title, i) for cfg, i in extra[:10])
        parts.append(f"{len(extra)} more matching not shown: {names} — mention them in one sentence")
    return "items: " + "; ".join(parts) + ". Do not repeat the shown items."
