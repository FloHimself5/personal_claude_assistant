"""In-process MCP server "learning": the model runs the lessons, the service keeps score."""

from __future__ import annotations

from typing import Any

from claude_agent_sdk import McpSdkServerConfig, create_sdk_mcp_server, tool

from .service import LearningService

NAMES = [
    f"mcp__learning__{n}"
    for n in (
        "learn_start", "learn_answer", "learn_finish", "learn_placement",
        "learn_story", "learn_settings", "learn_pause_today", "learn_add", "learn_progress",
    )
]  # fmt: skip

LEARNING_PROMPT = """\
Language learning (French): when the user wants to practise ("Französisch üben", "learn"), call
learn_start and run the session yourself: ask the due cards one at a time (front only), then teach
and quiz the new item. Rate cards with learn_answer (card_id + rating 1 again, 2 hard, 3 good, 4
easy). Free answers (translations, sentences) also go through learn_answer with answer +
correct_answer + reason: show the result as an inline correction (wrong ~~struck~~, right **bold**,
one short reason), never a lecture. End with learn_finish and show its summary (mistakes become
cards). learn_placement: a short placement chat once, then store the levels. learn_story writes a
story at the user's level (you write it, the tool sets the rules and saves it). learn_add saves a
word or phrase the user wants to keep. learn_settings changes immersion (which surfaces, French
days, random French days per week, full switch). learn_pause_today: "heute kein Französisch" / "not today" 
turns French off until midnight. learn_progress: streak and week. Only bare words and the level leave the
machine; never put names, addresses or mail text into lessons. When an [immersion: ...] line is
present, answer in French as it says (warnings, approvals, money, health stay German)."""


def _text(t: str) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": t}]}


def _err(e: Exception) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": f"Error: {e}"}], "is_error": True}


def build_tools(svc: LearningService) -> list[Any]:
    @tool(
        "learn_start",
        "Start today's learning session: due cards plus one new item (lesson step or card).",
        {},
    )
    async def learn_start(args: dict[str, Any]) -> dict[str, Any]:
        return _text(await svc.start())

    @tool(
        "learn_answer",
        "Record an answer. Card: card_id + rating (1-4). Free answer: answer + correct_answer (+ reason, "
        "meaning = German meaning for the correction card, correct = false to force a mistake). Returns the "
        "inline correction and XP.",
        {
            "type": "object",
            "properties": {
                "card_id": {"type": "integer"},
                "rating": {"type": "integer", "minimum": 1, "maximum": 4},
                "answer": {"type": "string"},
                "correct_answer": {"type": "string"},
                "correct": {"type": "boolean"},
                "reason": {"type": "string"},
                "meaning": {"type": "string"},
                "skill": {"type": "string", "enum": ["read", "listen", "speak", "write"]},
            },
        },
    )
    async def learn_answer(args: dict[str, Any]) -> dict[str, Any]:
        try:
            return _text(svc.answer(**{k: v for k, v in args.items() if v is not None}))
        except (ValueError, KeyError, TypeError) as e:
            return _err(e)

    @tool(
        "learn_finish",
        "End the session: XP, streak, summary; mistakes become cards. "
        "minutes is optional (default: elapsed).",
        {"type": "object", "properties": {"minutes": {"type": "number"}}},
    )
    async def learn_finish(args: dict[str, Any]) -> dict[str, Any]:
        return _text(svc.finish(args.get("minutes")))

    @tool(
        "learn_placement",
        "Without arguments: the placement-chat protocol. "
        "With read/listen/speak/write (CEFR A1-C2): store levels.",
        {
            "type": "object",
            "properties": {k: {"type": "string"} for k in ("read", "listen", "speak", "write")},
        },
    )
    async def learn_placement(args: dict[str, Any]) -> dict[str, Any]:
        try:
            return _text(svc.placement({k: v for k, v in args.items() if v}))
        except ValueError as e:
            return _err(e)

    @tool(
        "learn_story",
        "Without text: the brief for a story at the user's level (about 95% known words). "
        "With text (+ new_words "
        "[{front, back, en}]): save the story you wrote and add the new words as cards.",
        {
            "type": "object",
            "properties": {
                "topic": {"type": "string"},
                "text": {"type": "string"},
                "new_words": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "front": {"type": "string"},
                            "back": {"type": "string"},
                            "en": {"type": "string"},
                        },
                    },
                },
            },
        },
    )
    async def learn_story(args: dict[str, Any]) -> dict[str, Any]:
        if args.get("text"):
            return _text(svc.save_story(args.get("topic", ""), args["text"], args.get("new_words") or []))
        return _text(svc.story_brief(args.get("topic", "")))

    @tool(
        "learn_settings",
        "Show or change immersion: surfaces (chat, briefing, notifications, widgets, voice), french_days "
        "(mon..sun), french_days_random_per_week (0 = off), full_switch, rescue_switch (streak rescue), "
        "daily_goal_min. No arguments = show.",
        {
            "type": "object",
            "properties": {
                "surfaces": {"type": "array", "items": {"type": "string"}},
                "french_days": {"type": "array", "items": {"type": "string"}},
                "french_days_random_per_week": {"type": "integer"},
                "full_switch": {"type": "boolean"},
                "rescue_switch": {"type": "boolean"},
                "daily_goal_min": {"type": "integer"},
            },
        },
    )
    async def learn_settings(args: dict[str, Any]) -> dict[str, Any]:
        try:
            return _text(svc.update_settings(**args))
        except (ValueError, KeyError) as e:
            return _err(e)

    @tool(
        "learn_pause_today",
        'Switch French off for the rest of today ("heute kein Französisch", "not today"); '
        "resume=true ends the pause. Confirm in one short German sentence.",
        {"type": "object", "properties": {"resume": {"type": "boolean"}}},
    )
    async def learn_pause_today(args: dict[str, Any]) -> dict[str, Any]:
        return _text(svc.pause_today(not args.get("resume")))

    @tool(
        "learn_add",
        "Save a word or phrase as a card (front = French, back = German meaning, en = English meaning).",
        {
            "type": "object",
            "properties": {
                "front": {"type": "string"},
                "back": {"type": "string"},
                "en": {"type": "string"},
                "example": {"type": "string"},
                "tags": {"type": "array", "items": {"type": "string"}},
            },
            "required": ["front", "back"],
        },
    )
    async def learn_add(args: dict[str, Any]) -> dict[str, Any]:
        return _text(
            svc.add(
                args["front"], args["back"], args.get("example", ""), args.get("tags"), args.get("en", "")
            )
        )

    @tool("learn_progress", "Streak, due cards, today's goal, week report and levels.", {})
    async def learn_progress(args: dict[str, Any]) -> dict[str, Any]:
        return _text(svc.progress_text())

    return [
        learn_start,
        learn_answer,
        learn_finish,
        learn_placement,
        learn_story,
        learn_settings,
        learn_pause_today,
        learn_add,
        learn_progress,
    ]


def create_learning_server(svc: LearningService) -> tuple[McpSdkServerConfig, list[str]]:
    return create_sdk_mcp_server(name="learning", tools=build_tools(svc)), list(NAMES)
