"""Voice memo flow: split (one model call) -> one confirm card with a toggle per item -> save the selection.

The card's buttons are durable actions (core/actions.py): the whole state (items + selection) sits in each
button's payload, so a click works after a restart. A toggle re-posts the card with the new selection;
Save writes only the selected items; Discard writes nothing."""

from __future__ import annotations

import logging
import re
from collections import Counter
from collections.abc import Awaitable, Callable
from datetime import datetime
from pathlib import Path
from typing import Any

from ..core.actions import durable_choices, register_action
from ..core.interfaces import Card, CardButton, CardSection, Channel, send_with_actions
from .split import MemoItem, build_prompt, parse_items

log = logging.getLogger(__name__)

LABEL = {
    "todo": "To do",
    "shopping": "Shopping",
    "event": "Appointment",
    "reminder": "Reminder",
    "note": "Note",
}
Ask = Callable[[str], Awaitable[str | None]]
"""prompt -> the model's answer text."""
_QTY = re.compile(r"^(\d+(?:[.,]\d+)?)\s*([^\d\s]\S*)?$")


class MemoService:
    def __init__(
        self,
        ask: Ask | None,
        channels: dict[str, Channel],
        todos: Any,
        workspace: Path,
        kitchen: Any = None,
        calendar: Any = None,
        max_items: int = 20,
        clock: Callable[[], datetime] = datetime.now,
    ) -> None:
        self.ask, self.channels, self.todos, self.workspace = ask, channels, todos, workspace
        self.kitchen, self.calendar, self.max_items, self.clock = kitchen, calendar, max_items, clock
        register_action("memo.toggle", self._toggle_stored)
        register_action("memo.save", self._save_stored)
        register_action("memo.discard", self._discard)

    # -- split + card ----------------------------------------------------------------------------
    async def split(self, transcript: str) -> list[MemoItem]:
        if self.ask is None:
            return []
        answer = await self.ask(build_prompt(transcript, self.clock()))
        return parse_items(answer, self.max_items)

    async def propose(self, channel: Channel, chat_id: str, transcript: str) -> bool:
        """Split `transcript` and post the confirm card; False when nothing usable came out."""
        items = await self.split(transcript)
        if not items:
            return False
        await self.post_card(channel, chat_id, items, list(range(len(items))))
        return True

    @staticmethod
    def _payload(channel: Channel, chat_id: str, items: list[MemoItem], sel: list[int]) -> dict[str, Any]:
        return {
            "channel": getattr(channel, "name", ""),
            "chat_id": chat_id,
            "items": [i.to_dict() for i in items],
            "selected": sorted(sel),
        }

    async def post_card(self, channel: Channel, chat_id: str, items: list[MemoItem], sel: list[int]) -> None:
        base = self._payload(channel, chat_id, items, sel)
        choices: dict[str, Any] = {}
        for i in range(len(items)):
            label = f"{'✓' if i in sel else '○'} {i + 1}"
            p = {**base, "idx": i}

            async def live(p: dict[str, Any] = p) -> None:
                await self._toggle_stored(p)

            choices[label] = ("memo.toggle", p, live)

        async def save_live() -> None:
            await self._save_stored(base)

        choices[f"Save selected ({len(sel)})"] = ("memo.save", base, save_live)
        choices["Discard"] = ("memo.discard", {})
        actions = durable_choices(choices)
        lines = [self._line(i, it, i in sel) for i, it in enumerate(items)]
        text = "Voice memo: tap a number to switch an item on or off.\n" + "\n".join(lines)
        card = Card(
            title="Voice memo",
            subtitle=f"{len(sel)} of {len(items)} selected",
            accent="attention",
            sections=[
                CardSection(LABEL[t], [ln for ln, it in zip(lines, items, strict=True) if it.type == t])
                for t in LABEL
                if any(it.type == t for it in items)
            ],
            buttons=[CardButton(k) for k in actions],
            footer="Nothing is saved until you tap Save.",
        )
        await send_with_actions(channel, chat_id, text, actions, card=card, once=True)

    @staticmethod
    def _line(i: int, it: MemoItem, on: bool) -> str:
        extra = " · ".join(x for x in (it.qty, it.when) if x)
        return f"{'✓' if on else '○'} {i + 1}. [{LABEL[it.type]}] {it.text}" + (
            f" ({extra})" if extra else ""
        )

    # -- stored-action handlers (also the live path) -----------------------------------------------
    @staticmethod
    def _items(p: dict[str, Any]) -> list[MemoItem]:
        return [MemoItem(d["type"], d["text"], d.get("when"), d.get("qty")) for d in p.get("items", [])]

    def _chat(self, p: dict[str, Any]) -> tuple[Channel | None, str]:
        return self.channels.get(str(p.get("channel", ""))), str(p.get("chat_id", ""))

    async def _toggle_stored(self, p: dict[str, Any]) -> None:
        ch, chat = self._chat(p)
        if ch is None:
            return
        sel = {int(i) for i in p.get("selected", [])} ^ {int(p["idx"])}
        await self.post_card(ch, chat, self._items(p), sorted(sel))

    async def _discard(self, p: dict[str, Any]) -> None:
        return None

    async def _save_stored(self, p: dict[str, Any]) -> None:
        ch, chat = self._chat(p)
        items = self._items(p)
        chosen = [items[int(i)] for i in p.get("selected", []) if 0 <= int(i) < len(items)]
        summary = await self.save(chosen) if chosen else "Nothing selected, nothing saved."
        if ch is not None and chat:
            await send_with_actions(ch, chat, summary)

    # -- saving ------------------------------------------------------------------------------------
    async def save(self, items: list[MemoItem]) -> str:
        done: Counter[str] = Counter()
        failed: list[str] = []
        for it in items:
            try:
                kind = await self._save_one(it)
            except Exception as e:  # one bad item must not lose the rest
                # the item's text is the user's own words: it goes to the chat reply, not to the log
                log.warning("memo: could not save a %s item: %s", it.type, type(e).__name__)
                failed.append(it.text)
                continue
            done[kind] += 1
        parts = [f"{n} {LABEL[k].lower()}" for k, n in done.items()]
        out = f"Saved {sum(done.values())}: " + ", ".join(parts) + "." if done else "Nothing saved."
        if failed:
            out += " Could not save: " + "; ".join(failed)
        return out

    async def _save_one(self, it: MemoItem) -> str:
        t = it.type
        if t == "shopping":
            if self.kitchen is None:
                self.todos.add(f"Buy: {it.text}", "short", None, source="memo")
                return "todo"
            qty, unit = None, None
            if it.qty and (m := _QTY.match(it.qty.strip())):
                qty, unit = float(m[1].replace(",", ".")), m[2]
            self.kitchen.store.shopping_add(it.text, qty, unit)
            return "shopping"
        if t == "reminder":
            self.todos.add(it.text, "short", it.when, source="memo")
            return "reminder"
        if t == "event":
            if self.calendar is None or not it.when:
                self.todos.add(it.text + (f" ({it.when})" if it.when else ""), "short", None, source="memo")
                return "todo"
            from ..tools.calendar import calendar_add

            args = {"title": it.text, "start": it.when, "confirm": True}  # the card was the confirmation
            res = await calendar_add(self.calendar, args, None)
            if not res.startswith("Added"):
                raise RuntimeError(res)
            return "event"
        if t == "note":
            from ..tools.memory import append_daily

            res = append_daily(self.workspace, it.text, self.clock())
            if res.startswith("Error"):
                raise RuntimeError(res)
            return "note"
        self.todos.add(it.text, "short", None, source="memo")
        return "todo"
