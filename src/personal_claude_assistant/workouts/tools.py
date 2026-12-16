"""In-process MCP server "workouts": log, start, finish, last, progress, week, templates, exercise_add.

Built per turn so `workout_log` can post the confirm card (Undo) to the chat it came from."""

from __future__ import annotations

from typing import Any

from claude_agent_sdk import McpSdkServerConfig, create_sdk_mcp_server, tool

from ..core.interfaces import Channel
from .cards import log_text, post_log_card, post_proposals
from .chatplan import plan_text, progress
from .parse import parse
from .service import LB, WorkoutService, describe_sets

NAMES = [
    f"mcp__workouts__workout_{n}"
    for n in "log start finish last progress week templates exercise_add undo types plan apply".split()
]
WORKOUTS_PROMPT = (
    "Gym workouts (private log): sets reported in chat -> workout_log(text = their phrase, ONE exercise per "
    'call, never ask first; a card with Undo is shown), e.g. "Bankdrücken 3×8 mit 60", "3x8 at 60 bench", '
    '"bench 60x8, 60x8, 55x6". In a running workout from a type they fill its next open planned sets (reply: '
    '"Bench: 3/3 sets done, next: ..."); "make the last set 55" -> workout_log(fix_weight=55). '
    '"start push day" / "starte Push" -> workout_start(template=type), read the plan out; "finish" / '
    '"fertig" -> workout_finish: it posts the next-weight proposals as a card; say them in plain words '
    "(server numbers only, never your own maths) and ask once whether to apply. "
    '"yes"/"ja" -> workout_apply(); "only bench" -> workout_apply(exercises="bench"). Last time -> '
    "workout_last; progress -> workout_progress; week -> workout_week; types/plans (workout_types, "
    "workout_plan), custom exercises: other workout_* tools. No streaks, no pressure."
)


def _text(s: str) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": s}]}


def _lang(a: dict[str, Any]) -> str:
    return "de" if str(a.get("lang", "")).lower().startswith("de") else "en"


def create_workouts_server(
    svc: WorkoutService, channel: Channel | None = None, chat_id: str = ""
) -> tuple[McpSdkServerConfig, list[str]]:
    return create_sdk_mcp_server("workouts", tools=workout_tools(svc, channel, chat_id)), list(NAMES)


def workout_tools(svc: WorkoutService, channel: Channel | None = None, chat_id: str = "") -> list[Any]:
    S = {"type": "string"}

    @tool(
        "workout_log",
        "Log sets of ONE exercise from the user's phrase, e.g. 'Bankdrücken 3x8 mit 60', 'pull-ups 3x10', "
        "'plank 3x60s', 'bench +2.5' (last time +2.5 kg), 'squat +1 rep'; cardio keeps its numbers apart: "
        "'treadmill 30 min 11 km/h incline 5%', 'bike 20 min level 8', 'rower 2000 m' "
        "(incline in %, speed in km/h or mph, never a weight). Opens a workout if none is open. "
        "Optional exercise (name) when the text leaves it out; lang en|de for the reply. Fills the open "
        "workout's next planned sets when it has a plan. Correct the latest set: fix_weight and/or "
        "fix_reps (text may then be empty).",
        {
            "type": "object",
            "properties": {
                "text": S,
                "exercise": S,
                "lang": S,
                "fix_weight": {"type": "number"},
                "fix_reps": {"type": "integer"},
            },
        },
    )
    async def workout_log(a: dict[str, Any]) -> dict[str, Any]:
        lang = _lang(a)
        try:
            eid = svc.exercise_or_error(str(a["exercise"])).id if a.get("exercise") else None
            if a.get("fix_weight") is not None or a.get("fix_reps") is not None:
                kg = a.get("fix_weight")
                kg = None if kg is None else (float(kg) * LB if svc.unit == "lb" else float(kg))
                r = svc.correct_last(eid, kg, a.get("fix_reps"))
                ex = svc.store.exercise(r.exercise_id)
                w = svc.store.workout(r.workout_id)
                tail = progress(svc, w, ex, lang) if ex and w else ""
                return _text(f"Corrected last set: {describe_sets([r], svc.unit)}. {tail}".strip())
            if not str(a.get("text", "")).strip():
                return _text("Error: text is empty")
            logged = svc.log_text(str(a.get("text", "")), eid, source="chat")
        except (LookupError, ValueError) as e:
            return _text(f"Error: {e}")
        prog = progress(svc, logged.workout, logged.exercise, lang)
        extra = f" {prog}" if prog else ""
        if channel is not None and chat_id:
            await post_log_card(channel, chat_id, logged, svc.unit, lang)
            return _text(f"Saved and shown on a card with Undo: {log_text(logged, svc.unit, lang)}.{extra}")
        return _text(f"Saved: {log_text(logged, svc.unit, lang)}.{extra}")

    @tool(
        "workout_start",
        "Start a workout now: template = a workout type's name ('push day'; returns its plan), or a free "
        "workout (optional title).",
        {"type": "object", "properties": {"title": S, "template": S, "lang": S}},
    )
    async def workout_start(a: dict[str, Any]) -> dict[str, Any]:
        tid = None
        if a.get("template"):
            t = svc.find_template(str(a["template"]))
            if t is None:
                return _text(f"Error: no template like {a['template']!r}")
            tid = t.id
        try:
            w, new = svc.start(str(a.get("title", "")), tid, source="chat")
        except LookupError as e:
            return _text(f"Error: {e}")
        plan = plan_text(svc, w, _lang(a))
        head = f"{'Started' if new else 'Already open'}: workout #{w.id} ({w.title or 'no title'})."
        return _text(head + (f"\nPlan:\n{plan}" if plan else ""))
        "Finish the open workout and save it; posts next-weight proposals (if any) as a card with Apply / "

    @tool(
        "workout_finish",
        "Finish the open workout and save it; posts next-weight proposals (if any) as a card with Apply / "
        "Skip and returns them as text.",
        {"type": "object", "properties": {"lang": S}},
    )
    async def workout_finish(a: dict[str, Any]) -> dict[str, Any]:
        try:
            s = svc.finish()
        except LookupError as e:
            return _text(f"Error: {e}")
        await svc.finished(s)
        names = ", ".join(x["name"] for x in s["exercises"])
        pr = f", {s['prs']} PR set(s)" if s["prs"] else ""
        out = f"Saved: {s['minutes']} min, {s['sets']} sets ({names}), volume {s['volume']:g} kg{pr}."
        if props := await post_proposals(channel, chat_id, svc, s, _lang(a)):
            out += (
                "\nProposed next targets (server rule, on a card with Apply/Skip; tell the user in plain "
                "words, ask once, then workout_apply):\n" + props
            )
        return _text(out)

    @tool(
        "workout_last",
        "What the user did last time for an exercise ('what did I bench last time?').",
        {"type": "object", "properties": {"exercise": S, "lang": S}, "required": ["exercise"]},
    )
    async def workout_last(a: dict[str, Any]) -> dict[str, Any]:
        try:
            ex = svc.exercise_or_error(str(a["exercise"]))
        except LookupError as e:
            return _text(f"Error: {e}")
        return _text(svc.last_text(ex, _lang(a)))

    @tool(
        "workout_progress",
        "Progression of one exercise: sessions, top set, estimated 1RM (Epley), PRs over range "
        "4w|3m|1y|all (default 3m).",
        {"type": "object", "properties": {"exercise": S, "range": S, "lang": S}, "required": ["exercise"]},
    )
    async def workout_progress(a: dict[str, Any]) -> dict[str, Any]:
        try:
            ex = svc.exercise_or_error(str(a["exercise"]))
        except LookupError as e:
            return _text(f"Error: {e}")
        return _text(svc.progress_text(ex, str(a.get("range") or "3m"), _lang(a)))

    @tool(
        "workout_week",
        "This week's training: sessions, sets, volume, PRs.",
        {"type": "object", "properties": {}},
    )
    async def workout_week(a: dict[str, Any]) -> dict[str, Any]:
        return _text(svc.week_line() or "No workouts this week yet.")

    @tool(
        "workout_templates",
        "List templates, or save the last (or open) workout as a template: action list|save, name.",
        {"type": "object", "properties": {"action": S, "name": S}},
    )
    async def workout_templates(a: dict[str, Any]) -> dict[str, Any]:
        if str(a.get("action", "list")) == "save":
            ws = svc.store.workouts(1)
            if not ws:
                return _text("Error: no workout to save")
            try:
                t = svc.save_template(ws[0].id, str(a.get("name", "")))
            except (LookupError, ValueError) as e:
                return _text(f"Error: {e}")
            return _text(f"Template saved: {t.name}.")
        ts = svc.templates()
        if not ts:
            return _text("No templates yet (save a finished workout as one).")
        return _text("\n".join(f"• {t['name']}: {', '.join(t['exercises'])}" for t in ts))

    @tool(
        "workout_exercise_add",
        "Add a custom exercise: name, kind weight|bodyweight|time|distance, aliases (comma separated).",
        {"type": "object", "properties": {"name": S, "kind": S, "aliases": S}, "required": ["name"]},
    )
    async def workout_exercise_add(a: dict[str, Any]) -> dict[str, Any]:
        aliases = [x for x in str(a.get("aliases", "")).split(",") if x.strip()]
        try:
            e = svc.add_exercise(str(a["name"]), str(a.get("kind") or "weight"), aliases)
        except ValueError as e:
            return _text(f"Error: {e}")
        return _text(f"Exercise ready: {e.name_en} ({e.kind}).")

    @tool("workout_undo", "Remove the last logged entry.", {"type": "object", "properties": {}})
    async def workout_undo(a: dict[str, Any]) -> dict[str, Any]:
        return _text(svc.undo_last())

    @tool(
        "workout_types",
        "List the workout types (templates): exercises, progression rules and when each was last done.",
        {"type": "object", "properties": {}},
    )
    async def workout_types(a: dict[str, Any]) -> dict[str, Any]:
        ts = svc.templates()
        if not ts:
            return _text("No workout types yet.")
        lines = []
        for t in ts:
            rules = {i["rule"]["kind"] for i in t["items"]} - {"none"}
            last = f", last done {t['last_done'][:10]}" if t["last_done"] else ""
            lines.append(f"• {t['name']} (rev {t['rev']}{last}): {', '.join(t['exercises'])}"
                         + (f" [rules: {', '.join(sorted(rules))}]" if rules else ""))  # fmt: skip
        return _text("\n".join(lines))

    @tool(
        "workout_plan",
        "Show or edit the planned targets of a workout type in one call. Show: template (name). Edit one "
        "exercise: template + exercise + any of text ('3x8 @ 60 kg' = planned sets), rule none|linear|double "
        "(with step_kg, rep_min, rep_max), note. The exercise is added to the type when missing.",
        {
            "type": "object",
            "properties": {
                "template": S, "exercise": S, "text": S, "rule": S, "step_kg": {"type": "number"},
                "rep_min": {"type": "integer"}, "rep_max": {"type": "integer"}, "note": S, "lang": S,
            },
            "required": ["template"],
        },
    )  # fmt: skip
    async def workout_plan(a: dict[str, Any]) -> dict[str, Any]:
        lang = _lang(a)
        t = svc.find_template(str(a.get("template", "")))
        if t is None:
            return _text(f"Error: no workout type like {a.get('template')!r}")
        try:
            if a.get("exercise"):
                ex = svc.exercise_or_error(str(a["exercise"]))
                sets = None
                if a.get("text"):
                    p = parse(str(a["text"]), svc.unit)
                    if p is None or not p.sets:
                        return _text(f"Error: could not read sets from {a['text']!r} (try '3x8 @ 60 kg')")
                    sets = [
                        {"reps": s.reps, "weight_kg": s.weight_kg, "seconds": s.seconds, "metres": s.metres}
                        for s in p.sets
                    ]
                rule = None
                if a.get("rule"):
                    keys = ("step_kg", "rep_min", "rep_max")
                    rule = {"kind": str(a["rule"]), **{k: a[k] for k in keys if a.get(k) is not None}}
                note = None if a.get("note") is None else str(a["note"])
                t = svc.edit_template_exercise(t.id, ex.id, sets=sets, rule=rule, note=note)
        except (LookupError, ValueError) as e:
            return _text(f"Error: {e}")
        names = {e.id: e for e in svc.store.exercises()}
        lines = [f"{t.name} (rev {t.rev})"]
        for it in t.items:
            ex = names.get(it["exercise_id"])
            sets = [s for s in it["sets"] if s.get("type", "working") == "working"]
            plan = describe_sets(_rows(sets), svc.unit) if sets else "no plan"
            rule = it["rule"]["kind"]
            lines.append(
                f"- {ex.name(lang) if ex else '?'}: {plan}" + (f" [{rule}]" if rule != "none" else "")
            )
        return _text("\n".join(lines))

    @tool(
        "workout_apply",
        "Apply the next-weight proposals of the latest finished workout to its type (omit exercises = all; "
        "or comma separated names, e.g. 'bench').",
        {"type": "object", "properties": {"exercises": S, "workout_id": {"type": "integer"}}},
    )
    async def workout_apply(a: dict[str, Any]) -> dict[str, Any]:
        wid = a.get("workout_id")
        if wid is None:
            wid = next((w.id for w in svc.store.workouts(10) if svc.store.proposal(w.id)), None)
        if wid is None:
            return _text("Error: no proposals to apply")
        try:
            ids = None
            if str(a.get("exercises", "")).strip():
                names_in = str(a["exercises"]).split(",")
                ids = [svc.exercise_or_error(x.strip()).id for x in names_in if x.strip()]
            r = svc.apply_proposals(int(wid), ids)
        except (LookupError, ValueError) as e:
            return _text(f"Error: {e}")
        names = {e.id: e.name_en for e in svc.store.exercises()}
        got = ", ".join(names.get(i, "?") for i in r["applied"])
        return _text(f"Applied: {got}." if got else "Nothing to apply (already applied or no match).")

    tools = [
        workout_log, workout_start, workout_finish, workout_last, workout_progress, workout_week,
        workout_templates, workout_exercise_add, workout_undo, workout_types, workout_plan, workout_apply,
    ]  # fmt: skip
    return tools


def _rows(sets: list[dict[str, Any]]) -> list[Any]:
    from .parse import SetIn

    return [SetIn(s.get("weight_kg"), s.get("reps"), s.get("seconds"), s.get("metres")) for s in sets]


__all__ = ["NAMES", "WORKOUTS_PROMPT", "create_workouts_server", "describe_sets"]
