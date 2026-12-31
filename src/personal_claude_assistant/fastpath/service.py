"""The fast path: template candidates (matcher.py) -> resolved against live data -> run locally.

Runs only when exactly one action results; an unknown room, two different readings, extra clauses ("and
then ...") or a missing backend all return None, and the message goes to Claude unchanged. Logs only the
intent and the outcome, never the message text.
"""

from __future__ import annotations

import logging
import math
import re
from collections import Counter
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from ..core.interfaces import IncomingMessage, OutgoingMessage
from ..notes.service import NOTE_PREFIX
from .matcher import ON_WORDS, Candidate, candidates, minutes

log = logging.getLogger(__name__)

MARK = "⚡"
INTENTS = (
    "lights",
    "shopping",
    "timers",
    "reminders",
    "stock",
    "calendar",
    "notes",
    "lists",
    "workouts",
    "settings",
    "ideas",
)
MAX_ITEMS = 8
MAX_REMINDER_MIN = 24 * 60
CLAUSE_WORDS = {
    "then", "dann", "danach", "afterwards", "also", "auch", "ausserdem", "außerdem",
    "and", "und", "or", "oder",
    "but", "aber", "tomorrow", "morgen", "today", "heute", "remind", "erinnere",
    "if", "wenn", "falls", "because", "weil",
}  # fmt: skip
_CLAUSE_RX = re.compile(r"\b(?:and then|und dann|then|dann|danach|afterwards|aber|but)\b|[;:?]", re.I)
_ARTICLES = re.compile(
    r"^(?:the|my|a|an|some|any|der|die|das|den|dem|des|ein|eine|einen|etwas|noch)\s+", re.I
)
_DE_HINTS = re.compile(
    r"[äöüß]|\b(?:minuten?|sekunden?|stunden?|std|für|fuer|auf|mich|wir|ich|haben|licht|lichter|einkaufsliste|"
    r"liste|aus|ein|einen|einer|stelle?|mach|mache|schalte?|erinnere?|wo|ist|sind|im|noch)\b",
    re.I,
)
_LOC_DE = {"storage": "Vorrat", "fridge": "Kühlschrank", "freezer": "Gefrierfach"}

Run = Callable[[], Awaitable[str | OutgoingMessage]]


@dataclass
class Plan:
    intent: str
    lang: str
    key: tuple
    """Identity of the action: two candidates with the same key are one reading."""
    run: Run


def guess_lang(text: str) -> str:
    return "de" if _DE_HINTS.search(text) else "en"


def _strip_articles(s: str) -> str:
    prev = None
    while prev != s:
        prev, s = s, _ARTICLES.sub("", s.strip())
    return s.strip(" ,.")


def _t(lang: str, en: str, de: str) -> str:
    return f"{MARK} {de if lang == 'de' else en}"


class FastPath:
    def __init__(
        self,
        intents: set[str],
        *,
        home: Any = None,
        kitchen: Any = None,
        todos: Any = None,
        timers_on_phone: bool = False,
        now: Callable[[], datetime] = datetime.now,
        calendar: Any = None,
        channels: dict[str, Any] | None = None,
        notes: Any = None,
        lists: Any = None,
        workouts: Any = None,
        settings: Any = None,
        ideas: Any = None,
    ) -> None:
        self.ideas = ideas
        self.home, self.kitchen, self.todos = home, kitchen, todos
        self.notes = notes
        self.lists = lists
        self.workouts = workouts
        self.settings = settings
        self.calendar, self.channels = calendar, channels or {}
        self.timers_on_phone = timers_on_phone
        self.now = now
        need = {
            "lights": home,
            "shopping": kitchen,
            "stock": kitchen,
            "reminders": todos,
            "calendar": calendar,
            "notes": notes,
            "lists": lists,
            "workouts": workouts,
            "settings": settings,
            "ideas": ideas,
        }
        self.intents = {i for i in intents if i in INTENTS and need.get(i, True) is not None}
        if "timers" in self.intents and not (timers_on_phone or todos is not None):
            self.intents.discard("timers")
        self.stats: Counter[str] = Counter()
        if "calendar" in self.intents:
            from . import calendar_intent

            calendar_intent.register(self)

    # ---- entry --------------------------------------------------------------------------------
    async def plan(self, text: str, channel: str = "", chat_id: str = "") -> Plan | None:
        """The single action `text` asks for, or None (no match, ambiguous, unknown slot value)."""
        if not self.intents:
            return None
        if "notes" in self.intents and (m := NOTE_PREFIX.match(text)) is not None:
            return self._note_plan(m["t"].strip(), text)
        if "ideas" in self.intents:
            from ..ideas.service import ANNOY_PREFIX, ANNOYANCE, IDEA_PREFIX

            if (im := IDEA_PREFIX.match(text)) is not None:
                return self._idea_plan(im["t"].strip(), text, channel)
            if (am := ANNOY_PREFIX.match(text)) is not None:
                return self._idea_plan(am["t"].strip(), text, channel, ANNOYANCE)
        if "lists" in self.intents:
            from . import lists_intent

            if (lp := lists_intent.plan(self, text)) is not None:
                return lp
        if "workouts" in self.intents:
            from . import workout_intent

            if (wp := workout_intent.plan(self, text, channel, chat_id)) is not None:
                return wp
        if "settings" in self.intents:
            from . import settings_intent

            if (sp := settings_intent.plan(self, text, channel, chat_id)) is not None:
                return sp
        if "calendar" in self.intents:
            from . import calendar_intent

            if (cp := await calendar_intent.plan(self, text, channel, chat_id)) is not None:
                return cp
        found = candidates(text, self.intents)
        if not found:
            return None
        plans: dict[tuple, Plan] = {}
        langs: dict[tuple, set[str]] = {}
        for c in found:
            try:
                p = await self._resolve(c, channel, chat_id)
            except Exception as e:  # a backend that cannot answer now: let Claude handle it
                log.info("fastpath %s: lookup failed (%s)", c.intent, type(e).__name__)
                return None
            if p is not None:
                plans.setdefault(p.key, p)
                langs.setdefault(p.key, set()).add(p.lang)
        if len(plans) != 1:
            return None
        ((key, p),) = plans.items()
        if len(langs[key]) > 1:
            p.lang = guess_lang(text)
        return p

    def _note_plan(self, body: str, text: str) -> Plan | None:
        """ "note: ..." / "notiere: ...": the plain prefix saves the rest as a local note."""
        if not body or len(body) > 2000:
            return None
        lang = "de" if re.match(r"\s*(?:notiz|notiere|notier|merke?)", text, re.I) else "en"

        async def run() -> str:
            n = self.notes.add(body)
            return _t(lang, f"Noted (#{n.id}).", f"Notiert (#{n.id}).")

        return Plan("notes", lang, ("notes", body), run)

    def _idea_plan(self, body: str, text: str, channel: str, tag: str = "") -> Plan | None:
        """ "idea: ..." / "Idee: ...": saved to this instance's ideas.md."""
        if not body or len(body) > 1000:
            return None
        lang = "de" if re.match(r"\s*(?:idee|nervt|ärgert|stört)", text, re.I) else "en"
        source = "app" if channel == "app" else "chat"

        async def run() -> str:
            self.ideas.add(body, tag, source=source)
            return _t(lang, "Saved to your ideas list.", "In deiner Ideenliste gespeichert.")

        return Plan("ideas", lang, ("ideas", body), run)

    async def handle(self, msg: IncomingMessage) -> str | OutgoingMessage | None:
        if msg.written is not None:  # sent late: Claude is told when it was written, a fast path is not
            return None
        p = await self.plan(msg.text, msg.channel, msg.chat_id)
        if p is None:
            return None
        try:
            out = await p.run()
            result = "ok"
        except Exception as e:
            log.warning("fastpath %s: failed (%s)", p.intent, type(e).__name__)
            out = _t(p.lang, f"That didn't work: {e}", f"Das hat nicht geklappt: {e}")
            result = "error"
        self.stats[f"{p.intent}:{result}"] += 1
        log.info("fastpath %s: %s", p.intent, result)
        return out

    async def _resolve(self, c: Candidate, channel: str, chat_id: str) -> Plan | None:
        fn = {
            "lights": self._lights,
            "shopping": self._shopping,
            "timers": self._timer,
            "reminders": self._reminder,
            "stock": self._stock,
        }[c.intent]
        return await fn(c, channel, chat_id)

    # ---- lights -------------------------------------------------------------------------------
    async def _lights(self, c: Candidate, channel: str, chat_id: str) -> Plan | None:
        from ..smarthome.service import ALL_WORDS, alias_id, find_alias, norm

        on = ON_WORDS.get(c.slots.get("onoff", "").lower()) if "onoff" in c.slots else None
        pct: float | None = None
        if "pct" in c.slots:
            pct = float(c.slots["pct"])
            if pct > 100:
                return None
        if on is None and pct is None:
            return None
        home = await self.home.home()
        room = c.slots.get("room")
        q = norm(_strip_articles(room)) if room is not None else "all"
        if not q:
            return None
        if q in ALL_WORDS:
            if home.all is None:
                return None
            rtype, rid, name = "grouped_light", home.all.grouped_light, ""
        elif (al := find_alias(getattr(self.home, "aliases", None), room or "")) is not None and al[0] >= 2.9:
            rtype, rid, name = "alias", alias_id(al[1]), al[1]  # a light group: resolved locally, no model
        else:
            hits = [
                ("grouped_light", g.grouped_light, g.name)
                for g in home.groups
                if g.grouped_light and _same(g.name, q)
            ]
            hits += [("light", lt.id, lt.name) for lt in home.lights.values() if _same(lt.name, q)]
            if len(hits) != 1:
                return None
            rtype, rid, name = hits[0]
        lang = c.lang

        async def run() -> str:
            await self.home.set_by_id(rtype, rid, on=on, brightness=pct)
            who_en, who_de = (name, name) if name else ("All lights", "Alle Lichter")
            if q in ALL_WORDS and on is not None and pct is None and hasattr(self.home, "switch_light_plugs"):
                from ..smarthome.service import plugs_phrase

                done, failed = await self.home.switch_light_plugs(on)
                inc_en, bad_en = plugs_phrase(done, failed, "en")
                inc_de, bad_de = plugs_phrase(done, failed, "de")
                word = ("on", "an") if on else ("off", "aus")
                return _t(
                    lang,
                    f"{who_en} {word[0]}{inc_en}.{bad_en}",
                    f"{who_de} {word[1]}{inc_de}.{bad_de}",
                )
            if pct is not None and pct > 0:
                return _t(lang, f"{who_en} at {pct:g}%.", f"{who_de} auf {pct:g} %.")
            if pct == 0 or on is False:
                return _t(lang, f"{who_en} off.", f"{who_de} aus.")
            return _t(lang, f"{who_en} on.", f"{who_de} an.")

        return Plan("lights", c.lang, ("lights", rid, on, pct), run)

    # ---- shopping list ------------------------------------------------------------------------
    async def _shopping(self, c: Candidate, channel: str, chat_id: str) -> Plan | None:
        from ..kitchen.units import parse_item

        raw = c.slots.get("items", "")
        if _CLAUSE_RX.search(raw):
            return None
        parts = [
            p for p in re.split(r"\s*(?:,|&|\band\b|\bund\b|\bsowie\b)\s*", raw, flags=re.I) if p.strip()
        ]
        if not 0 < len(parts) <= MAX_ITEMS:
            return None
        explicit = bool(re.search(r"einkauf|shopping|grocer", c.text, re.I))
        store = self.kitchen.store
        items: list[tuple[str, float | None, str | None]] = []
        for part in parts:
            name, qty, unit = parse_item(_strip_articles(part))
            words = name.lower().split()
            if not name or len(words) > 4 or len(name) > 40 or CLAUSE_WORDS & set(words):
                return None
            if (
                not explicit and store.find_product(name) is None
            ):  # "add X" / "X on the list": known items only
                return None
            items.append((name, qty, unit))
        lang = c.lang

        async def run() -> str:
            added = [store.shopping_add(n, q, u) for n, q, u in items]
            names = ", ".join(i.text for i in added)
            return _t(lang, f"On the shopping list: {names}.", f"Auf der Einkaufsliste: {names}.")

        key = ("shopping", tuple((n.lower(), q, u) for n, q, u in items))
        return Plan("shopping", c.lang, key, run)

    # ---- timers -------------------------------------------------------------------------------
    async def _timer(self, c: Candidate, channel: str, chat_id: str) -> Plan | None:
        mins = minutes(c.slots.get("n", ""), c.slots.get("unit", ""))
        if mins is None or not 0 < mins <= MAX_REMINDER_MIN:
            return None
        lang = c.lang
        if self.timers_on_phone and channel == "app":
            from ..core.device_actions import action_card, set_timer

            async def phone() -> OutgoingMessage:
                action = set_timer(mins, "", self.now())
                _, card = action_card([action])
                end = action["ends_at"]
                text = _t(lang, f"Timer {mins:g} min (ends {end}).", f"Timer {mins:g} Min. (Ende {end}).")
                return OutgoingMessage(chat_id, text, card=card)

            return Plan("timers", c.lang, ("timers", mins), phone)
        if self.todos is None:
            return None
        return self._remind_plan("timers", c.lang, f"⏱ Timer ({mins:g} min)", mins)

    # ---- reminders ----------------------------------------------------------------------------
    async def _reminder(self, c: Candidate, channel: str, chat_id: str) -> Plan | None:
        mins = minutes(c.slots.get("n", ""), c.slots.get("unit", ""))
        what = " ".join(c.slots.get("what", "").split()).strip(" ,.")
        if mins is None or not 0 < mins <= MAX_REMINDER_MIN or not what or len(what) > 200:
            return None
        if _CLAUSE_RX.search(what) or re.search(r"\b(?:in|um|at)\s+\d", what, re.I):
            return None  # "... and then ...", a second time ("at 5") -> Claude
        return self._remind_plan("reminders", c.lang, what, mins)

    def _remind_plan(self, intent: str, lang: str, text: str, mins: float) -> Plan:
        """A timed todo due in `mins` (whole minutes, rounded up); the reminders loop announces it then."""
        due = self.now() + timedelta(minutes=max(1, math.ceil(mins)))
        due_s = f"{due:%Y-%m-%d %H:%M}"

        async def run() -> str:
            todo = self.todos.add(text, "short", due_s)
            return _t(
                lang,
                f"Reminder at {due:%H:%M}: {todo.text} (#{todo.id}).",
                f"Erinnerung um {due:%H:%M}: {todo.text} (#{todo.id}).",
            )

        return Plan(intent, lang, (intent, text.lower(), math.ceil(mins)), run)

    # ---- stock lookup -------------------------------------------------------------------------
    async def _stock(self, c: Candidate, channel: str, chat_id: str) -> Plan | None:
        from ..kitchen.service import loc_label
        from ..kitchen.units import fmt_qty

        name = _strip_articles(c.slots.get("product", ""))
        if not name or len(name.split()) > 4 or _CLAUSE_RX.search(name):
            return None
        store = self.kitchen.store
        product = store.find_product(name)
        if product is None:  # only products the kitchen knows; "where is my phone" goes to Claude
            return None
        lang = c.lang

        async def run() -> str:
            if product.always:
                return _t(lang, f"{MARK} {product.name}: always there.", f"{MARK} {product.name}: immer da.")
            rows = store.stock_of(product.id)
            if not rows:
                return _t(lang, f"No {product.name} in stock.", f"{product.name}: nichts im Vorrat.")
            by_loc: dict[str, list[str]] = {}
            for r in rows:
                label = (
                    _LOC_DE.get(r.location, loc_label(r.location)) if lang == "de" else loc_label(r.location)
                )
                by_loc.setdefault(label, []).append(fmt_qty(r.qty, r.unit))
            where = " · ".join(f"{loc} {', '.join(q for q in qs if q)}".strip() for loc, qs in by_loc.items())
            return f"{MARK} {product.name}: {where}"

        return Plan("stock", c.lang, ("stock", product.id), run)

    # ---- /fast --------------------------------------------------------------------------------
    def overview(self) -> str:
        examples = {
            "lights": '"kitchen light off" · "Licht im Arbeitszimmer aus" · "dim the bedroom to 40%"',
            "shopping": '"milk and eggs on the shopping list" · "Milch auf die Einkaufsliste" · "add milk"',
            "timers": '"timer 10 minutes" · "Stell einen Timer für 5 Minuten"',
            "reminders": '"remind me in 20 minutes to call back" · "Erinnere mich in 20 Minuten an den Ofen"',
            "stock": '"where is the rice in stock?" · "Haben wir noch Eier?"',
            "notes": '"note: gift idea for Sam #ideas" · "notiere: Zahnarzt anrufen" (local note)',
            "ideas": '"idea: smart plugs for the lamps" · "Idee: ..." (ideas list)',
            "lists": '"add socks to the packing list" · "Socken auf die Packliste" (existing lists only)',
            "calendar": '"Dentist Tuesday 3 pm" · "Zahnarzt Dienstag 15 Uhr" (asks Yes/No before saving)',
            "workouts": '"bench 3x8 @ 60" · "Kniebeuge 5×5 mit 80" · "plank 3x60s" (card with Undo)',
            "settings": '"Sprachausgabe aus" · "turn off voice replies" · "dark mode on" (card with Undo)',
        }
        lines = [
            f"{MARK} Fast path: these run instantly, without a model turn (anything unsure goes to Claude)."
        ]
        for intent in INTENTS:
            state = "on" if intent in self.intents else "off"
            lines.append(f"• {intent} ({state}): {examples[intent]}")
        if self.stats:
            lines.append("Since start: " + ", ".join(f"{k} {v}" for k, v in sorted(self.stats.items())))
        return "\n".join(lines)


def _same(name: str, q: str) -> bool:
    from ..smarthome.service import norm

    n = norm(name)
    return n == q or n.replace(" ", "") == q.replace(" ", "")
