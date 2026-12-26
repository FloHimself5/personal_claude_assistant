# ruff: noqa: E501
"""In-process MCP server "us": dates, question answer/skip, appreciation notes, surprises, pause."""

from __future__ import annotations

from typing import Any

from claude_agent_sdk import McpSdkServerConfig, create_sdk_mcp_server, tool

from .service import UsService

NAMES = [
    f"mcp__us__us_{n}"
    for n in (
        "dates", "question_answer", "thanks_send", "surprise", "pause", "bucket_add", "bucket_list",
        "bucket_swipe", "bucket_done", "date_night", "presence", "interest",
    )
]  # fmt: skip
US_PROMPT = (
    "Us (a couple, two Jarvis; hard privacy wall): you only know what your own person tells you and what the us "
    "tools return. Never look in, quote or guess anything from the partner's workspace, memory or chats. "
    "Important dates: us_dates (action add/list/remove; shared=true only when the user wants the partner "
    "to be reminded too). Appreciation: when the user wants to thank or praise the partner, call us_thanks_send; "
    "it is delivered at a calm moment. Surprises (us_surprise) exist only for this user: never mention "
    "them to the partner or in shared places; they are asked 'reveal now?' at the reveal time. "
    "A line [us: ...] in a turn says the user is answering the question of the day: call us_question_answer "
    "(skip=true to decline). Skipping is silent. No streaks, no scores, no extra nagging. "
    "Bucket list: us_bucket_add for 'add to our bucket list'; swipes are private (us_bucket_swipe), never guess or "
    "reveal the partner's vote; us_bucket_list view=matches answers 'what did we both say yes to?'; us_bucket_done ticks "
    "a match off. Date night: us_date_night action=propose fits the user's own calendar; action=ask asks "
    "the partner (surprise=true only if the user wants a surprise). Bookings are links only, never book anything. "
    "Shared interests: us_interest action=share proposes an interest as 'ours'; it only becomes shared when the partner "
    "confirms too (they get a Yes/No card); either can action=unshare. Never reveal the partner's private "
    "interests. "
    "Presence: us_presence gives the partner's coarse state (home, away, on the way ~ETA, paused, unknown) and "
    "what the user shares; it never knows where anyone is, so never guess places."
)


def _text(s: str) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": s}]}


def create_us_server(svc: UsService) -> tuple[McpSdkServerConfig, list[str]]:
    S = {"type": "string"}
    B = {"type": "boolean"}
    N = {"type": "integer"}

    def _enum(*v: str) -> dict[str, Any]:
        return {"type": "string", "enum": list(v)}

    async def _err(fn, a: dict[str, Any]) -> dict[str, Any]:
        try:
            return _text(await fn(a))
        except (ValueError, LookupError) as e:
            return _text(f"Error: {e}")

    def _bad(a: dict[str, Any]) -> dict[str, Any]:
        return _text(f"Error: unknown action '{a.get('action', '')}'.")

    @tool(
        "us_dates",
        "Important dates. action=add: title, date (YYYY-MM-DD, or MM-DD for yearly ones), kind (anniversary, "
        "birthday, trip, concert, other), optional yearly, lead_days (default 21 and 7 days before), shared "
        "(also remind the partner). action=list: upcoming dates with countdowns. action=remove: id of one of "
        "the user's own dates.",
        {
            "type": "object",
            "properties": {
                "action": _enum("add", "list", "remove"), "title": S, "date": S, "kind": S, "yearly": B,
                "shared": B, "id": N, "lead_days": {"type": "array", "items": N},
            },
            "required": ["action"],
        },
    )  # fmt: skip
    async def us_dates(a: dict[str, Any]) -> dict[str, Any]:
        act = a.get("action")
        if act == "list":
            return _text(svc.dates_text())
        if act == "remove":
            return _text(
                "Removed." if svc.store.remove_date(int(a.get("id", 0))) else "No such date of yours."
            )
        if act != "add":
            return _bad(a)
        try:
            i = svc.add_date(
                str(a.get("title", "")), str(a.get("date", "")), str(a.get("kind", "other")),
                a.get("yearly"), a.get("lead_days"), bool(a.get("shared")),
            )  # fmt: skip
        except ValueError as e:
            return _text(f"Error: {e}")
        return _text(f"Saved date #{i}.")

    @tool(
        "us_question_answer",
        "Answer the open question of the day. text: the user's answer (the partner sees it only after both "
        "answered). skip=true instead of text: skip today's question (silent for the partner).",
        {"type": "object", "properties": {"text": S, "skip": B}},
    )
    async def us_question_answer(a: dict[str, Any]) -> dict[str, Any]:
        if a.get("skip"):
            return _text(svc.skip())
        try:
            return _text(await svc.answer(str(a.get("text", ""))))
        except (ValueError, LookupError) as e:
            return _text(f"Error: {e}")

    @tool(
        "us_thanks_send",
        "Pass an appreciation note to the partner (delivered at a calm moment, shown as 'from <person>').",
        {"type": "object", "properties": {"text": S}, "required": ["text"]},
    )
    async def us_thanks_send(a: dict[str, Any]) -> dict[str, Any]:
        try:
            return _text(svc.send_note(str(a.get("text", ""))))
        except (ValueError, LookupError) as e:
            return _text(f"Error: {e}")

    @tool(
        "us_surprise",
        "Surprises for the partner (private to this user). action=create: title, reveal_at (YYYY-MM-DD[ HH:MM]; "
        "then the user is asked whether to reveal), optional notes, event_start/event_end (adds a private "
        "calendar event, others see busy only). action=list: the user's open surprises. action=cancel: delete "
        "one by id without revealing anything.",
        {
            "type": "object",
            "properties": {
                "action": _enum("create", "list", "cancel"), "title": S, "reveal_at": S, "notes": S,
                "event_start": S, "event_end": S, "id": N,
            },
            "required": ["action"],
        },
    )  # fmt: skip
    async def us_surprise(a: dict[str, Any]) -> dict[str, Any]:
        act = a.get("action")
        if act == "list":
            rows = svc.private.open()
            return _text(
                "\n".join(f"#{s['id']} {s['title']} (reveal {s['reveal_at'][:16]})" for s in rows) or "None."
            )
        if act == "cancel":
            return _text("Deleted." if svc.private.delete(int(a.get("id", 0))) else "No such surprise.")
        if act != "create":
            return _bad(a)
        try:
            i = await svc.create_surprise(
                str(a.get("title", "")), str(a.get("reveal_at", "")), str(a.get("notes", "")),
                str(a.get("event_start", "")), str(a.get("event_end", "")),
            )  # fmt: skip
        except ValueError as e:
            return _text(f"Error: {e}")
        return _text(f"Surprise #{i} saved (only you can see it).")

    @tool(
        "us_pause",
        "Pause or resume everything of 'us' for this user (questions, reminders, notes).",
        {"type": "object", "properties": {"on": B}, "required": ["on"]},
    )
    async def us_pause(a: dict[str, Any]) -> dict[str, Any]:
        svc.set_paused(bool(a.get("on")))
        return _text("Paused." if a.get("on") else "Back on.")

    @tool(
        "us_bucket_add",
        "Add an idea to the couple's bucket list: title, kind (trip, restaurant, activity, try), optional link.",
        {"type": "object", "properties": {"title": S, "kind": S, "link": S}, "required": ["title"]},
    )
    async def us_bucket_add(a: dict[str, Any]) -> dict[str, Any]:
        async def go(a):
            i = svc.bucket.add(
                str(a.get("title", "")), str(a.get("kind", "try")), svc.now(), str(a.get("link", ""))
            )
            return f"Added #{i} (your own vote is yes)."

        return await _err(go, a)

    @tool(
        "us_bucket_list",
        "Bucket list views. view=deck: ideas this user has not swiped yet. view=matches: ideas you both said "
        "yes to (and the done ones with date).",
        {"type": "object", "properties": {"view": _enum("deck", "matches")}, "required": ["view"]},
    )
    async def us_bucket_list(a: dict[str, Any]) -> dict[str, Any]:
        if a.get("view") == "deck":
            return _text(
                "\n".join(f"#{r['id']} {r['title']} ({r['kind']})" for r in svc.bucket.deck())
                or "Nothing to swipe."
            )
        if a.get("view") != "matches":
            return _text(f"Error: unknown view '{a.get('view', '')}'.")
        return _text(svc.bucket.matches_text() + "\n\nDone:\n" + svc.bucket.done_text())

    @tool(
        "us_bucket_swipe",
        "Private vote on an idea (id or title): yes, maybe or no. Only a mutual match becomes visible.",
        {"type": "object", "properties": {"idea": S, "vote": S}, "required": ["idea", "vote"]},
    )
    async def us_bucket_swipe(a: dict[str, Any]) -> dict[str, Any]:
        async def go(a):
            item = svc.bucket.find(str(a.get("idea", "")))
            if item is None:
                raise LookupError("no such idea")
            hit = svc.bucket.swipe(item["id"], str(a.get("vote", "")), svc.now())
            return "Saved. It's a match!" if hit else "Saved (private)."

        return await _err(go, a)

    @tool(
        "us_bucket_done",
        "Tick off a match (id or title) with today's date and an optional note / photo link.",
        {"type": "object", "properties": {"idea": S, "note": S, "link": S}, "required": ["idea"]},
    )
    async def us_bucket_done(a: dict[str, Any]) -> dict[str, Any]:
        async def go(a):
            item = svc.bucket.find(str(a.get("idea", "")))
            if item is None:
                raise LookupError("no such idea")
            svc.bucket.done(item["id"], svc.now(), str(a.get("note", "")), str(a.get("link", "")))
            return "Ticked off."

        return await _err(go, a)

    @tool(
        "us_date_night",
        "Date night. action=propose: free evenings from the user's OWN calendar with the bucket list matches, a "
        "budget hint and weather. action=ask: ask the partner about proposal number n (1-3) of the last propose; "
        "surprise=true: the partner only gets 'Keep <day> evening free'.",
        {
            "type": "object",
            "properties": {"action": _enum("propose", "ask"), "n": N, "surprise": B},
            "required": ["action"],
        },
    )
    async def us_date_night(a: dict[str, Any]) -> dict[str, Any]:
        act = a.get("action")
        if act == "propose":
            return _text(svc.planner.text(await svc.planner.propose()))
        if act != "ask":
            return _bad(a)

        async def go(a):
            props = await svc.planner.propose()
            n = int(a.get("n", 1))
            if not 1 <= n <= len(props):
                raise ValueError("no such proposal")
            return await svc.planner.ask(props[n - 1], bool(a.get("surprise")))

        return await _err(go, a)

    @tool(
        "us_presence",
        "The partner's coarse presence (home / away / on the way with a rough ETA / paused / unknown) and what "
        "the user shares. Only the user switches sharing on or off (app: Us, or /presence on | off | pause).",
        {"type": "object", "properties": {}},
    )
    async def us_presence(_a: dict[str, Any]) -> dict[str, Any]:
        if svc.presence is None:
            return _text("Presence is not available.")
        return _text(svc.presence.status())

    @tool(
        "us_interest",
        "Shared 'us' interests. action=list: interests both partners said yes to and the user's own open "
        "proposals. action=share: propose one of the user's interests (name, optional kind); the partner is "
        "asked, it is only shared if both say yes. action=unshare: stop sharing an interest (name); either "
        "partner can do this at any time.",
        {
            "type": "object",
            "properties": {"action": _enum("list", "share", "unshare"), "name": S, "kind": S},
            "required": ["action"],
        },
    )
    async def us_interest(a: dict[str, Any]) -> dict[str, Any]:
        act = a.get("action")
        if act == "list":
            return _text(svc.sint.text())
        if act == "unshare":
            return _text(svc.unshare_interest(str(a.get("name", ""))))
        if act != "share":
            return _bad(a)

        async def go(a):
            return svc.propose_interest(str(a.get("name", "")), str(a.get("kind", "")))

        return await _err(go, a)

    server = create_sdk_mcp_server(
        name="us",
        tools=[
            us_dates, us_question_answer, us_thanks_send, us_surprise, us_pause, us_bucket_add,
            us_bucket_list, us_bucket_swipe, us_bucket_done, us_date_night, us_presence, us_interest,
        ],
    )  # fmt: skip
    return server, list(NAMES)
