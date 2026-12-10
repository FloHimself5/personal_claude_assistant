"""Result attachments (REPORT ``file=`` items) and per-mode result action buttons."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from ..core.interfaces import Card, CardButton
from .items import available
from .registry import Attach, ItemAction, ItemActions
from .report import Report

REVISE_HINT = "Reply to this message to request changes."


@dataclass
class Picked:
    files: list[Path] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    """``name (reason)`` for each `file=` item not attached."""


def _check(raw: str, root: Path, cfg: Attach) -> tuple[Path | None, str]:
    p = Path(raw).expanduser()
    if not p.is_absolute():
        p = root / p
    try:
        real = p.resolve(strict=True)
    except (OSError, RuntimeError):
        return None, "not found"
    if not real.is_relative_to(root):
        return None, "outside the agent folder"
    if not real.is_file():
        return None, "not a file"
    if real.suffix.lower().lstrip(".") not in cfg.extensions:
        return None, "type not allowed"
    if real.stat().st_size > cfg.max_mb * 1024 * 1024:
        return None, f"larger than {cfg.max_mb:g} MB"
    return real, ""


def pick_files(items: list[dict[str, str]], folder: Path, cfg: Attach) -> Picked:
    """Files named by ``file=`` items that resolve (symlinks too) inside `folder`, have an allowed
    extension and size; at most ``cfg.max_files``. Everything else is listed in ``skipped``."""
    root = folder.expanduser().resolve()
    out = Picked()
    for item in items:
        raw = (item.get("file") or "").strip()
        if not raw:
            continue
        name = Path(raw).name or raw
        real, why = _check(raw, root, cfg)
        if real is None:
            out.skipped.append(f"{name} ({why})")
        elif real in out.files:
            continue
        elif len(out.files) >= cfg.max_files:
            out.skipped.append(f"{name} (more than {cfg.max_files} files)")
        else:
            out.files.append(real)
    return out


def report_fields(r: Report) -> dict[str, str]:
    """Template values: item keys (first item having the key wins), then headline and status."""
    vals: dict[str, str] = {}
    for item in r.items:
        for k, v in item.items():
            if v.strip():
                vals.setdefault(k, v)
    vals["headline"] = r.headline
    vals["status"] = r.status
    return vals


def actions_for(result_actions: dict[str, list[ItemAction]], mode: str | None) -> list[ItemAction]:
    return list(result_actions.get(mode or "default", []))


def usable(actions: list[ItemAction], fields: dict[str, str]) -> list[ItemAction]:
    """Acknowledge-only actions and those whose goal can be filled from `fields`."""
    return available(ItemActions(actions=actions), fields)


def result_actions_card(
    r: Report, actions: list[ItemAction], footer: str, picked: Picked, chosen: str = ""
) -> Card:
    """Card with the result buttons (none once `chosen`); replying to it requests changes."""
    lines = []
    if picked.files:
        lines.append("📎 " + ", ".join(p.name for p in picked.files))
    if picked.skipped:
        lines.append("Not attached: " + "; ".join(picked.skipped))
    lines.append(f"**{chosen}**" if chosen else REVISE_HINT)
    return Card(
        title=r.headline or "Result",
        subtitle="\n".join(lines),
        accent="ok" if chosen else "default",
        buttons=[] if chosen else [CardButton(a.label) for a in actions],
        footer=footer,
    )
