"""In-process MCP server "calendar": list, add, update, delete events (writes need the user's OK).

With a `confirm` callback (Discord Yes/No buttons in the current chat) writes wait for the click; without
one, a write returns a summary and only runs when called again with confirm=true."""

from __future__ import annotations

import asyncio
import sys
from collections.abc import Awaitable, Callable
from datetime import date, datetime, timedelta
from typing import Any

from claude_agent_sdk import McpSdkServerConfig, create_sdk_mcp_server, tool

from ..calendar_g.auth import CalendarAuthError
from ..calendar_g.client import CalendarError, Event, GoogleCalendarClient
from ..calendar_g.format import agenda, line
from ..connections.source import CalendarSource
from ..core.actions import durable_choices, register_action
from ..core.interfaces import Channel, send_with_actions

Confirm = Callable[[str], Awaitable[bool | None]]
"""summary -> True (yes), False (no), None (no answer)."""

_WHEN = "YYYY-MM-DD[ HH:MM]"
MAX_DAYS = 62
CONFIRM_TIMEOUT = 300


def _text(s: str) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": s}]}


def parse_when(s: str, client: GoogleCalendarClient) -> datetime | date:
    s = str(s).strip().replace("T", " ")
    if len(s) == 10:
        return date.fromisoformat(s)
    dt = datetime.fromisoformat(s)
    return dt.astimezone(client.tz) if dt.tzinfo else dt.replace(tzinfo=client.tz)


def _midnight(d: date, client: GoogleCalendarClient) -> datetime:
    return datetime(d.year, d.month, d.day, tzinfo=client.tz)


def _when_body(x: datetime | date) -> dict[str, str]:
    return {"dateTime": x.isoformat()} if isinstance(x, datetime) else {"date": x.isoformat()}


def _end(
    raw: Any, start: datetime | date, client: GoogleCalendarClient, length: timedelta
) -> datetime | date:
    """End from user input: date (inclusive last day), datetime, bare HH:MM (same day), or start+length."""
    if not raw:
        return start + length
    raw = str(raw).strip()
    if isinstance(start, datetime) and len(raw) == 5 and raw[2] == ":":
        h, m = int(raw[:2]), int(raw[3:])
        return start.replace(hour=h, minute=m)
    end = parse_when(raw, client)
    if not isinstance(start, datetime):
        return (end.date() if isinstance(end, datetime) else end) + timedelta(days=1)
    if not isinstance(end, datetime):
        raise ValueError("end needs a time for a timed event")
    return end


async def _gate(summary: str, args: dict[str, Any], confirm: Confirm | None) -> str | None:
    """None = go ahead; else the text to return instead of writing."""
    if confirm is not None:
        ok = await confirm(summary)
        if ok is None:
            return f"No answer from the user; not done: {summary}"
        return None if ok else f"User declined; not done: {summary}"
    if args.get("confirm") is True:
        return None
    return f"Not done yet. Confirm with the user: {summary}\nIf they agree, call again with confirm=true."


async def _locate(client: GoogleCalendarClient, args: dict[str, Any]) -> str:
    if args.get("calendar"):
        return (await client.resolve(args["calendar"])).id
    return client.calendar_of(str(args["id"])) or (await client.resolve(None)).id


def _route(client: Any) -> tuple[Any, bool]:
    """(client to use for a write, True when the phone is the source and the write goes by command)."""
    if isinstance(client, CalendarSource):
        if client.active() == "phone":
            return client, True
        return client.google_client(), False
    return client, False


def _guard(fn: Callable[..., Awaitable[str]]) -> Callable[..., Awaitable[str]]:
    async def wrapped(*a: Any) -> str:
        try:
            return await fn(*a)
        except (CalendarError, CalendarAuthError, ValueError, KeyError, TypeError) as e:
            return f"Error: {e}"

    return wrapped


@_guard
async def calendar_list(client: GoogleCalendarClient, args: dict[str, Any]) -> str:
    start = parse_when(args["start"], client)
    s = start if isinstance(start, datetime) else _midnight(start, client)
    end_raw = args.get("end")
    if end_raw:
        end = parse_when(end_raw, client)
        e = end if isinstance(end, datetime) else _midnight(end + timedelta(days=1), client)
    else:
        e = _midnight(s.date() + timedelta(days=1), client)
    if e <= s:
        raise ValueError("end must be after start")
    if e - s > timedelta(days=MAX_DAYS):
        raise ValueError(f"range is limited to {MAX_DAYS} days")
    events = await client.events(s, e)
    return agenda(events, s.date(), (e - timedelta(microseconds=1)).date(), ids=True)


@_guard
async def calendar_week(client: GoogleCalendarClient, args: dict[str, Any]) -> str:
    """Compact agenda of the next `days` days (default 7) with free evenings marked."""
    from ..calendar_g.nlp import week_agenda

    days = max(1, min(int(args.get("days") or 7), 14))
    today = client.today()
    s = _midnight(today, client)
    events = await client.events(s, _midnight(today + timedelta(days=days), client))
    return week_agenda(events, today, days)


def draft_args(text: str, now: datetime) -> dict[str, Any]:
    """`calendar_add` arguments from a phrase ("Dentist Tuesday 3 pm", "Zahnarzt Dienstag 15 Uhr"), or
    ValueError saying what is missing."""
    from ..calendar_g.nlp import parse_event

    d = parse_event(text, now)
    if d is None:
        raise ValueError("no date or title found; use calendar_add with an explicit start")
    if d.at is None:
        why = "the hour is ambiguous (am/pm?)" if d.ambiguous_time else "no time given"
        raise ValueError(f"{why} for '{d.title}' on {d.day:%a %d.%m.}: ask the user, then use calendar_add")
    return {"title": d.title, "start": d.start_text()}


@_guard
async def calendar_quick_add(
    client: GoogleCalendarClient, args: dict[str, Any], confirm: Confirm | None
) -> str:
    """Parse the phrase relative to today, then go through `calendar_add` (and so its confirm card)."""
    now = datetime.now(client.tz)
    parsed = draft_args(str(args.get("text") or ""), now)
    if args.get("calendar"):
        parsed["calendar"] = args["calendar"]
    if args.get("confirm") is True:
        parsed["confirm"] = True
    return await calendar_add(client, parsed, confirm)


def _describe(e: Event) -> str:
    when = f"{e.start:%a %d.%m.}"
    return f"{when} {line(e, ids=False)}" + (f" @ {e.location}" if e.location else "")


@_guard
async def calendar_add(client: GoogleCalendarClient, args: dict[str, Any], confirm: Confirm | None) -> str:
    client, by_phone = _route(client)
    if by_phone:
        from ..connections import calwrite

        return await calwrite.add(client, args, confirm, sys.modules[__name__])
    title = str(args.get("title") or "").strip()
    if not title:
        raise ValueError("title is required")
    start = parse_when(args["start"], client)
    if args.get("all_day") and isinstance(start, datetime):
        start = start.date()
    length = timedelta(hours=1) if isinstance(start, datetime) else timedelta(days=1)
    end = _end(args.get("end"), start, client, length)
    if end <= start:  # type: ignore[operator]
        raise ValueError("end must be after start")
    cal = await client.resolve(args.get("calendar"))
    body: dict[str, Any] = {"summary": title, "start": _when_body(start), "end": _when_body(end)}
    if args.get("location"):
        body["location"] = str(args["location"])
    preview = Event("", cal.id, cal.name, title, start, end, str(args.get("location") or ""))
    if stop := await _gate(f"Add {_describe(preview)}", args, confirm):
        return stop
    ev = await client.create(cal.id, body)
    return f"Added [{ev.id}]."


@_guard
async def calendar_update(client: GoogleCalendarClient, args: dict[str, Any], confirm: Confirm | None) -> str:
    client, by_phone = _route(client)
    if by_phone:
        from ..connections import calwrite

        return await calwrite.update(client, args, confirm, sys.modules[__name__])
    event_id = str(args["id"])
    cal_id = await _locate(client, args)
    cur = await client.get(cal_id, event_id)
    patch: dict[str, Any] = {}
    if args.get("title"):
        patch["summary"] = str(args["title"])
    if args.get("location") is not None:
        patch["location"] = str(args["location"])
    start, end = cur.start, cur.end
    if args.get("start"):
        new_start = parse_when(args["start"], client)
        length = end - start  # type: ignore[operator]
        if isinstance(new_start, datetime) != isinstance(start, datetime):
            length = timedelta(hours=1) if isinstance(new_start, datetime) else timedelta(days=1)
        start, end = new_start, new_start + length
    if args.get("end"):
        end = _end(args["end"], start, client, timedelta(0))
    if (start, end) != (cur.start, cur.end):
        if end <= start:  # type: ignore[operator]
            raise ValueError("end must be after start")
        patch["start"], patch["end"] = _when_body(start), _when_body(end)
    if not patch:
        return "Nothing to change."
    after = Event(
        cur.id,
        cur.calendar_id,
        cur.calendar,
        patch.get("summary", cur.title),
        start,
        end,
        patch.get("location", cur.location),
    )
    if stop := await _gate(f"Change {_describe(cur)} → {_describe(after)}", args, confirm):
        return stop
    await client.update(cal_id, event_id, patch)
    return f"Updated [{event_id}]."


@_guard
async def calendar_delete(client: GoogleCalendarClient, args: dict[str, Any], confirm: Confirm | None) -> str:
    client, by_phone = _route(client)
    if by_phone:
        from ..connections import calwrite

        return await calwrite.delete(client, args, confirm, sys.modules[__name__])
    event_id = str(args["id"])
    cal_id = await _locate(client, args)
    cur = await client.get(cal_id, event_id)
    if stop := await _gate(f"Delete {_describe(cur)}", args, confirm):
        return stop
    await client.delete(cal_id, event_id)
    return f"Deleted [{event_id}]."


async def _confirm_after_restart(p: dict[str, Any]) -> None:
    return None  # never runs: `alive` is False once the waiting write is gone


register_action("calendar.confirm", _confirm_after_restart, alive=lambda p: False)


def button_confirm(channel: Channel, chat_id: str, timeout: float = CONFIRM_TIMEOUT) -> Confirm:
    """Yes/No buttons in the chat; resolves on click or None on timeout. Channels with `send_actions` get
    durable buttons: answered once across channels, a clear "expired, ask again" after a restart (the
    waiting write died with the process)."""

    async def ask(summary: str) -> bool | None:
        fut: asyncio.Future[bool] = asyncio.get_running_loop().create_future()

        async def on_choice(label: str) -> None:
            if not fut.done():
                fut.set_result(label == "Yes")

        text = f"Calendar: {summary}?"
        if getattr(channel, "send_actions", None) is not None:

            def live(label: str) -> Callable[[], Awaitable[None]]:
                return lambda: on_choice(label)

            actions = durable_choices(
                {o: ("calendar.confirm", {"answer": o}, live(o)) for o in ("Yes", "No")}, ttl=timeout
            )
            await send_with_actions(channel, chat_id, text, actions, once=True)
        else:
            await channel.ask_buttons(chat_id, text, ["Yes", "No"], on_choice, timeout=timeout)
        try:
            return await asyncio.wait_for(fut, timeout)
        except TimeoutError:
            return None

    return ask


def create_calendar_server(
    client: GoogleCalendarClient, confirm: Confirm | None = None
) -> tuple[McpSdkServerConfig, list[str]]:
    two_step = {"confirm": {"type": "boolean"}} if confirm is None else {}
    note = "" if confirm is None else " Asks the user."
    opt = {"calendar": {"type": "string"}}

    @tool(
        "calendar_list",
        f"List events. Dates {_WHEN}; date-only end is inclusive; end default = start day.",
        {
            "type": "object",
            "properties": {"start": {"type": "string"}, "end": {"type": "string"}},
            "required": ["start"],
        },
    )
    async def lst(args: dict[str, Any]) -> dict[str, Any]:
        return _text(await calendar_list(client, args))

    @tool(
        "calendar_add",
        f"Add event. start {_WHEN} (date = all-day); end optional (default 1h); end may be HH:MM.{note}",
        {
            "type": "object",
            "properties": {
                "title": {"type": "string"},
                "start": {"type": "string"},
                "end": {"type": "string"},
                "all_day": {"type": "boolean"},
                "location": {"type": "string"},
                **opt,
                **two_step,
            },
            "required": ["title", "start"],
        },
    )
    async def add(args: dict[str, Any]) -> dict[str, Any]:
        return _text(await calendar_add(client, args, confirm))

    @tool(
        "calendar_update",
        f"Change event by id; only given fields. New start keeps the duration.{note}",
        {
            "type": "object",
            "properties": {
                "id": {"type": "string"},
                "title": {"type": "string"},
                "start": {"type": "string"},
                "end": {"type": "string"},
                "location": {"type": "string"},
                **opt,
                **two_step,
            },
            "required": ["id"],
        },
    )
    async def upd(args: dict[str, Any]) -> dict[str, Any]:
        return _text(await calendar_update(client, args, confirm))

    @tool(
        "calendar_delete",
        f"Delete event by id.{note}",
        {"type": "object", "properties": {"id": {"type": "string"}, **opt, **two_step}, "required": ["id"]},
    )
    async def dele(args: dict[str, Any]) -> dict[str, Any]:
        return _text(await calendar_delete(client, args, confirm))

    @tool(
        "calendar_week",
        "The user's agenda for the next 7 days (optional `days`, max 14): a heading per day, times, and "
        "'free evening' where nothing is planned 18:00-22:00. Use for 'what's my week?', 'was steht diese "
        "Woche an?', 'which evening is free?'.",
        {"type": "object", "properties": {"days": {"type": "integer"}}},
    )
    async def week(args: dict[str, Any]) -> dict[str, Any]:
        return _text(await calendar_week(client, args))

    @tool(
        "calendar_quick_add",
        "Draft an event from one German or English phrase ('Dentist Tuesday 3 pm', 'Zahnarzt Dienstag 15 "
        "Uhr', 'lunch tomorrow 12:30', 'Arzt am 24.12. um 10 Uhr'). Dates are relative to today; 1h long. "
        f"The phrase needs a clear time, otherwise ask the user.{note}",
        {
            "type": "object",
            "properties": {"text": {"type": "string"}, **opt, **two_step},
            "required": ["text"],
        },
    )
    async def quick(args: dict[str, Any]) -> dict[str, Any]:
        return _text(await calendar_quick_add(client, args, confirm))

    names = (
        "calendar_list",
        "calendar_add",
        "calendar_update",
        "calendar_delete",
        "calendar_week",
        "calendar_quick_add",
    )
    server = create_sdk_mcp_server(name="calendar", tools=[lst, add, upd, dele, week, quick])
    return server, [f"mcp__calendar__{n}" for n in names]
