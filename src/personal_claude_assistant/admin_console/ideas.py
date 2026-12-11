"""Read-only ideas card for the console Overview: count and latest lines per instance.

These are the user's own feature wishes ("ideas you send to the admin"), so the admin may read them for
every instance. Only each instance's ``workspace/ideas.md`` is read; nothing is written."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ..ideas.store import FILE_NAME, read_ideas

LATEST = 3


def ideas_path(ctx: Any, name: str) -> Path | None:
    """The ideas file of instance ``name`` (managed: its folder; classic: this workspace)."""
    if ctx is None:
        return None
    if getattr(ctx, "instances", None) is not None:
        from ..instances.home import instance_dir

        try:
            return instance_dir(name) / "workspace" / FILE_NAME
        except ValueError:
            return None
    return Path(ctx.settings.agent.workspace) / FILE_NAME


def collect(ctx: Any, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out = []
    for r in rows:
        name = str(r.get("name") or "")
        path = ideas_path(ctx, name)
        found = read_ideas(path) if path else []
        out.append({"name": name, "count": len(found), "latest": [i.line() for i in found[-LATEST:]][::-1]})
    return out
