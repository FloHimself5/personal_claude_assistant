"""I10 "Watch tonight": an evening My day item (from ~17:00) with up to 3 episodes of followed shows that
air tonight or were released today (streaming counts), else 1-2 genre picks the TVmaze source cached.
Zero tokens; spoiler-flagged shows only show "S2E5 tonight"."""

from __future__ import annotations

import json
from datetime import datetime
from typing import TYPE_CHECKING, Any

from .sources.tvmaze import PICKS_KEY

if TYPE_CHECKING:
    from .service import InterestsService

FROM_HOUR = 17
MAX_ITEMS = 3


def watch_tonight(svc: InterestsService, now: datetime) -> list[dict[str, Any]]:
    if now.hour < FROM_HOUR:
        return []
    shows = {i.id: i for i in svc.active() if i.kind == "show"}
    lines: list[tuple[float, str]] = []
    for e in svc.store.events():
        it = shows.get(e.interest_id)
        if it is None or e.type != "episode":
            continue
        if datetime.fromtimestamp(e.ts, now.tzinfo).date() != now.date():
            continue
        title = str(e.payload.get("spoiler_title") or e.title) if it.spoiler else e.title
        lines.append((e.ts, title))
    lines.sort()
    detail = "Watch tonight"
    if not lines:
        try:
            data = json.loads(svc.store.get(PICKS_KEY) or "{}")
        except ValueError:
            data = {}
        if data.get("day") == now.date().isoformat():
            for p in data.get("picks", []):
                when = "released today" if p.get("streaming") else f"tonight {p.get('time', '')}".strip()
                lines.append((float(p.get("ts", 0)), f"{p['show']} {p['tag']} {when} (you might like)"))
            detail = "Watch tonight · picks"
    if not lines:
        return []
    title = "Watch tonight: " + "; ".join(t for _, t in lines[:MAX_ITEMS])
    return [{"time": None, "kind": "interest", "title": title, "detail": detail, "done": False}]
