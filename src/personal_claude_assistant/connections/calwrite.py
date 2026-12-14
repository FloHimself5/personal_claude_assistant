"""Calendar writes while the phone is the calendar source (C02, P07): confirm first, then queue a
`calendar.write` command; the phone inserts the event and acks. Not acked in time -> "queued"."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from .commands import DONE, FAILED, QUEUED, UNREACHABLE, Outcome

QUEUED_TEXT = "Queued: the phone did not answer yet, it will be {done} when it is online."


def _event_body(title: str, start: Any, end: Any, location: str, all_day: bool) -> dict[str, Any]:
    return {
        "title": title,
        "start": start.isoformat(),
        "end": end.isoformat(),
        "all_day": all_day,
        "location": location,
    }


def _text(o: Outcome, done: str, queued: str) -> str:
    if o.state == DONE:
        return f"{done} on the phone."
    if o.state == FAILED:
        return f"The phone could not do it: {o.error}"
    if o.state in (QUEUED, UNREACHABLE):
        return QUEUED_TEXT.format(done=queued)
    return f"Error: {o.state}"


async def _send(src: Any, payload: dict[str, Any]) -> Outcome:
    svc = src.connections
    if svc is None:
        raise ValueError("phone calendar writes are not available (connections off)")
    out = await svc.commands.send(
        "calendar.write", payload, timeout=svc.settings.connections.command_timeout_seconds, persist=True
    )
    if out.state == DONE:
        svc.store.record("calendar", f"write {payload['op']}")
    return out


async def add(src: Any, args: dict[str, Any], confirm: Any, h: Any) -> str:
    """`h` = the tools.calendar helpers module (parse_when, _end, _gate, _describe)."""
    title = str(args.get("title") or "").strip()
    if not title:
        raise ValueError("title is required")
    start = h.parse_when(args["start"], src)
    if args.get("all_day") and isinstance(start, datetime):
        start = start.date()
    length = timedelta(hours=1) if isinstance(start, datetime) else timedelta(days=1)
    end = h._end(args.get("end"), start, src, length)
    if end <= start:
        raise ValueError("end must be after start")
    cal = src.phone.resolve_calendar(args.get("calendar"))
    loc = str(args.get("location") or "")
    from ..calendar_g.client import Event

    preview = Event("", cal.id, cal.shown, title, start, end, loc)
    if stop := await h._gate(f"Add {h._describe(preview)}", args, confirm):
        return stop
    body = _event_body(title, start, end, loc, not isinstance(start, datetime))
    out = await _send(src, {"op": "create", "calendar_id": cal.id, "event": body})
    return _text(out, "Added", "added")


async def update(src: Any, args: dict[str, Any], confirm: Any, h: Any) -> str:
    cur = src.phone.get_event(str(args["id"]))
    if cur is None:
        raise ValueError(f"unknown event {args['id']!r}")
    patch: dict[str, Any] = {}
    if args.get("title"):
        patch["title"] = str(args["title"])
    if args.get("location") is not None:
        patch["location"] = str(args["location"])
    start, end = cur.start, cur.end
    if args.get("start"):
        new_start = h.parse_when(args["start"], src)
        length = end - start
        if isinstance(new_start, datetime) != isinstance(start, datetime):
            length = timedelta(hours=1) if isinstance(new_start, datetime) else timedelta(days=1)
        start, end = new_start, new_start + length
    if args.get("end"):
        end = h._end(args["end"], start, src, timedelta(0))
    if (start, end) != (cur.start, cur.end):
        if end <= start:
            raise ValueError("end must be after start")
        patch["start"], patch["end"] = start.isoformat(), end.isoformat()
    if not patch:
        return "Nothing to change."
    from ..calendar_g.client import Event

    after = Event(
        cur.id, cur.calendar_id, cur.calendar, patch.get("title", cur.title), start, end,
        patch.get("location", cur.location),
    )  # fmt: skip
    if stop := await h._gate(f"Change {h._describe(cur)} → {h._describe(after)}", args, confirm):
        return stop
    out = await _send(
        src, {"op": "update", "calendar_id": cur.calendar_id, "event_id": cur.id, "patch": patch}
    )
    return _text(out, "Updated", "updated")


async def delete(src: Any, args: dict[str, Any], confirm: Any, h: Any) -> str:
    cur = src.phone.get_event(str(args["id"]))
    if cur is None:
        raise ValueError(f"unknown event {args['id']!r}")
    if stop := await h._gate(f"Delete {h._describe(cur)}", args, confirm):
        return stop
    out = await _send(src, {"op": "delete", "calendar_id": cur.calendar_id, "event_id": cur.id})
    return _text(out, "Deleted", "deleted")
