# ruff: noqa: E501
"""In-process MCP server "us": dates, question answer/skip, appreciation notes, surprises, pause."""

from __future__ import annotations

from typing import Any

from claude_agent_sdk import McpSdkServerConfig, create_sdk_mcp_server, tool

from .service import UsService

NAMES = [
    f"mcp__us__us_{n}"
    for n in (
        "date_add", "date_list", "date_remove", "question_answer", "question_skip", "thanks_send",
        "surprise_create", "surprise_list", "surprise_cancel", "pause",
        "bucket_add", "bucket_deck", "bucket_swipe", "bucket_matches", "bucket_done", "date_propose", "date_ask", "presence", "interest_share", "interest_list", "interest_unshare",
    )
]  # fmt: skip
US_PROMPT = (
    "Us (a couple, two Jarvis; hard privacy wall): you only know what your own person tells you and what the us "
    "tools return. Never look in, quote or guess anything from the partner's workspace, memory or chats. "
    "Important dates: us_date_add/us_date_list/us_date_remove (shared=true only when the user wants the partner "
    "to be reminded too). Appreciation: when the user wants to thank or praise the partner, call us_thanks_send; "
    "it is delivered at a calm moment. Surprises (us_surprise_create) exist only for this user: never mention "
    "them to the partner or in shared places; they are asked 'reveal now?' at the reveal time. "
    "A line [us: ...] in a turn says the user is answering the question of the day: call us_question_answer or "
    "us_question_skip. Skipping is silent. No streaks, no scores, no extra nagging. "
    "Bucket list: us_bucket_add for 'add to our bucket list'; swipes are private (us_bucket_swipe), never guess or "
    "reveal the partner's vote; us_bucket_matches answers 'what did we both say yes to?'; us_bucket_done ticks "
    "a match off. Date night: us_date_propose fits the user's own calendar; us_date_ask asks the partner "
    "(surprise=true only if the user wants a surprise). Bookings are links only, never book anything. "
    "Shared interests: us_interest_share proposes an interest as 'ours'; it only becomes shared when the partner "
    "confirms too (they get a Yes/No card); either can us_interest_unshare. Never reveal the partner's private "
    "interests. "
    "Presence: us_presence gives the partner's coarse state (home, away, on the way ~ETA, paused, unknown) and "
    "what the user shares; it never knows where anyone is, so never guess places."
)


def _text(s: str) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": s}]}


def create_us_server(svc: UsService) -> tuple[McpSdkServerConfig, list[str]]:
    S = {"type": "string"}
    B = {"type": "boolean"}

    @tool(
        "us_date_add",
        "Save an important date: title, date (YYYY-MM-DD, or MM-DD for yearly ones), kind (anniversary, "
        "birthday, trip, concert, other), optional yearly, lead_days (default 21 and 7 days before), shared "
        "(also remind the partner).",
        {
            "type": "object",
            "properties": {
                "title": S, "date": S, "kind": S, "yearly": B, "shared": B,
                "lead_days": {"type": "array", "items": {"type": "integer"}},
            },
            "required": ["title", "date"],
        },
    )  # fmt: skip
    async def us_date_add(a: dict[str, Any]) -> dict[str, Any]:
        try:
            i = svc.add_date(
                str(a.get("title", "")), str(a.get("date", "")), str(a.get("kind", "other")),
                a.get("yearly"), a.get("lead_days"), bool(a.get("shared")),
            )  # fmt: skip
        except ValueError as e:
            return _text(f"Error: {e}")
        return _text(f"Saved date #{i}.")

    @tool(
        "us_date_list", "List upcoming important dates with countdowns.", {"type": "object", "properties": {}}
    )
    async def us_date_list(_a: dict[str, Any]) -> dict[str, Any]:
        return _text(svc.dates_text())

    @tool(
        "us_date_remove",
        "Remove one of the user's own dates by id.",
        {"type": "object", "properties": {"id": {"type": "integer"}}, "required": ["id"]},
    )
    async def us_date_remove(a: dict[str, Any]) -> dict[str, Any]:
        return _text("Removed." if svc.store.remove_date(int(a.get("id", 0))) else "No such date of yours.")

    @tool(
        "us_question_answer",
        "Save the user's answer to the open question of the day. The partner sees it only after both answered.",
        {"type": "object", "properties": {"text": S}, "required": ["text"]},
    )
    async def us_question_answer(a: dict[str, Any]) -> dict[str, Any]:
        try:
            return _text(await svc.answer(str(a.get("text", ""))))
        except (ValueError, LookupError) as e:
            return _text(f"Error: {e}")

    @tool(
        "us_question_skip",
        "Skip today's question (silent for the partner).",
        {"type": "object", "properties": {}},
    )
    async def us_question_skip(_a: dict[str, Any]) -> dict[str, Any]:
        return _text(svc.skip())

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
        "us_surprise_create",
        "Plan a surprise for the partner. Stored only for this user until reveal_at (YYYY-MM-DD[ HH:MM]); then "
        "the user is asked whether to reveal. Optional event_start/event_end add a private calendar event "
        "(others see busy only).",
        {
            "type": "object",
            "properties": {"title": S, "reveal_at": S, "notes": S, "event_start": S, "event_end": S},
            "required": ["title", "reveal_at"],
        },
    )
    async def us_surprise_create(a: dict[str, Any]) -> dict[str, Any]:
        try:
            i = await svc.create_surprise(
                str(a.get("title", "")), str(a.get("reveal_at", "")), str(a.get("notes", "")),
                str(a.get("event_start", "")), str(a.get("event_end", "")),
            )  # fmt: skip
        except ValueError as e:
            return _text(f"Error: {e}")
        return _text(f"Surprise #{i} saved (only you can see it).")

    @tool("us_surprise_list", "List this user's open surprises.", {"type": "object", "properties": {}})
    async def us_surprise_list(_a: dict[str, Any]) -> dict[str, Any]:
        rows = svc.private.open()
        return _text(
            "\n".join(f"#{s['id']} {s['title']} (reveal {s['reveal_at'][:16]})" for s in rows) or "None."
        )

    @tool(
        "us_surprise_cancel",
        "Delete one of the user's surprises by id (without revealing anything).",
        {"type": "object", "properties": {"id": {"type": "integer"}}, "required": ["id"]},
    )
    async def us_surprise_cancel(a: dict[str, Any]) -> dict[str, Any]:
        return _text("Deleted." if svc.private.delete(int(a.get("id", 0))) else "No such surprise.")

    @tool(
        "us_pause",
        "Pause or resume everything of 'us' for this user (questions, reminders, notes).",
        {"type": "object", "properties": {"on": B}, "required": ["on"]},
    )
    async def us_pause(a: dict[str, Any]) -> dict[str, Any]:
        svc.set_paused(bool(a.get("on")))
        return _text("Paused." if a.get("on") else "Back on.")

    def _err(fn):
        async def run(a: dict[str, Any]) -> dict[str, Any]:
            try:
                return _text(await fn(a))
            except (ValueError, LookupError) as e:
                return _text(f"Error: {e}")

        return run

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

        return await _err(go)(a)

    @tool("us_bucket_deck", "Ideas this user has not swiped yet.", {"type": "object", "properties": {}})
    async def us_bucket_deck(_a: dict[str, Any]) -> dict[str, Any]:
        return _text(
            "\n".join(f"#{r['id']} {r['title']} ({r['kind']})" for r in svc.bucket.deck())
            or "Nothing to swipe."
        )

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

        return await _err(go)(a)

    @tool(
        "us_bucket_matches",
        "Ideas you both said yes to (and the done ones with date).",
        {"type": "object", "properties": {}},
    )
    async def us_bucket_matches(_a: dict[str, Any]) -> dict[str, Any]:
        return _text(svc.bucket.matches_text() + "\n\nDone:\n" + svc.bucket.done_text())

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

        return await _err(go)(a)

    @tool(
        "us_date_propose",
        "Propose free evenings from the user's OWN calendar with the bucket list matches, a budget hint and weather.",
        {"type": "object", "properties": {}},
    )
    async def us_date_propose(_a: dict[str, Any]) -> dict[str, Any]:
        return _text(svc.planner.text(await svc.planner.propose()))

    @tool(
        "us_date_ask",
        "Ask the partner about proposal number n (1-3) of the last us_date_propose. surprise=true: the partner "
        "only gets 'Keep <day> evening free'.",
        {"type": "object", "properties": {"n": {"type": "integer"}, "surprise": B}, "required": ["n"]},
    )
    async def us_date_ask(a: dict[str, Any]) -> dict[str, Any]:
        async def go(a):
            props = await svc.planner.propose()
            n = int(a.get("n", 1))
            if not 1 <= n <= len(props):
                raise ValueError("no such proposal")
            return await svc.planner.ask(props[n - 1], bool(a.get("surprise")))

        return await _err(go)(a)

    @tool(
        "us_presence",
        "The partner's coarse presence (home / away / on the way with a rough ETA / paused / unknown) and what "
        "the user shares. Pause or resume with /presence.",
        {"type": "object", "properties": {}},
    )
    async def us_presence(_a: dict[str, Any]) -> dict[str, Any]:
        if svc.presence is None:
            return _text("Presence is not available.")
        return _text(svc.presence.status())

    @tool(
        "us_interest_share",
        "Propose one of the user's interests as a shared 'us' interest (name, optional kind). The partner is asked; "
        "it is only shared if both say yes.",
        {"type": "object", "properties": {"name": S, "kind": S}, "required": ["name"]},
    )
    async def us_interest_share(a: dict[str, Any]) -> dict[str, Any]:
        async def go(a):
            return svc.propose_interest(str(a.get("name", "")), str(a.get("kind", "")))

        return await _err(go)(a)

    @tool(
        "us_interest_list",
        "The interests both partners said yes to, and the user's own open proposals.",
        {"type": "object", "properties": {}},
    )
    async def us_interest_list(_a: dict[str, Any]) -> dict[str, Any]:
        return _text(svc.sint.text())

    @tool(
        "us_interest_unshare",
        "Stop sharing an interest (name); either partner can do this at any time.",
        {"type": "object", "properties": {"name": S}, "required": ["name"]},
    )
    async def us_interest_unshare(a: dict[str, Any]) -> dict[str, Any]:
        return _text(svc.unshare_interest(str(a.get("name", ""))))

    server = create_sdk_mcp_server(
        name="us",
        tools=[
            us_date_add, us_date_list, us_date_remove, us_question_answer, us_question_skip, us_thanks_send,
            us_surprise_create, us_surprise_list, us_surprise_cancel, us_pause,
            us_bucket_add, us_bucket_deck, us_bucket_swipe, us_bucket_matches, us_bucket_done,
            us_date_propose, us_date_ask, us_presence,
            us_interest_share, us_interest_list, us_interest_unshare,
        ],
    )  # fmt: skip
    return server, list(NAMES)
