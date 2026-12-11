"""What Jarvis learned: the lasting facts that are new or changed since the last weekly review, as a card with
Keep / Edit / Forget per fact.

Everything is local: it reads the instance's own fact store (`<workspace>/memory/facts.db`), so one instance
never shows another's facts. "New or changed" = a fact text that was not in the snapshot taken at the last
review (an edited fact is a new text). Keep remembers the confirmation, Forget removes the fact from the
fact store and every topic file, Edit rewrites it in place. The buttons are durable actions
(core/actions.py): they keep working after a restart."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from ..config import LearnedConfig
from ..core.actions import durable, durable_choices, register_action
from ..core.interfaces import Card, CardButton, CardRow
from ..memory import topics
from ..memory.store import FactStore, default_db

log = logging.getLogger("assistant")

DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
KEPT_MAX = 500
TTL = 14 * 86400.0
FIRST_WINDOW_DAYS = 7
"""Without an earlier review only facts dated within this window count as new."""
CLIP = 220

Post = Callable[[str, Card, dict[str, Any]], Awaitable[None]]
Say = Callable[[str], Awaitable[None]]


def fact_id(key: str) -> str:
    """Short stable id of a fact (its normalised text) for `/learned edit <id> ...`."""
    return hashlib.sha1(key.encode("utf-8")).hexdigest()[:6]


@dataclass(frozen=True)
class Item:
    id: str
    key: str
    text: str
    date: str


class Learned:
    def __init__(
        self,
        cfg: LearnedConfig,
        workspace: Path,
        state_path: Path,
        post: Post | None = None,
        say: Say | None = None,
        quiet: Callable[[], bool] | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.cfg, self.ws, self.state_path = cfg, workspace, state_path
        self.post, self.say, self.quiet = post, say, quiet
        self.clock = clock or (lambda: datetime.now().astimezone())
        self.register_actions()

    # ---- state -------------------------------------------------------------------------------------
    def _load(self) -> dict[str, Any]:
        try:
            data = json.loads(self.state_path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _save(self, st: dict[str, Any]) -> None:
        st["kept"] = st.get("kept", [])[-KEPT_MAX:]
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        self.state_path.write_text(json.dumps(st), encoding="utf-8")

    # ---- facts -------------------------------------------------------------------------------------
    def _facts(self) -> list[Item]:
        store = FactStore(default_db(self.ws))
        try:
            store.sync(self.ws)
            return [Item(fact_id(k := topics.norm(f.text)), k, f.text, f.date) for f in store.long_term()]
        finally:
            store.close()

    def pending(self) -> list[Item]:
        """New or changed facts not yet answered: since the last review's snapshot, plus the ones that
        review showed and nobody answered."""
        st = self._load()
        facts = self._facts()
        kept = set(st.get("kept", []))
        if "snapshot" in st:
            known = set(st["snapshot"])
            opened = set(st.get("open", []))
            fresh = [f for f in facts if f.key not in known or f.key in opened]
        else:
            cut = (self.clock().date() - timedelta(days=FIRST_WINDOW_DAYS)).isoformat()
            fresh = [f for f in facts if f.date >= cut]
        return [f for f in fresh if f.key not in kept]

    def find(self, ident: str) -> Item | None:
        ident = ident.strip().lower().lstrip("#")
        return next((f for f in self._facts() if f.id == ident), None)

    # ---- the three answers -------------------------------------------------------------------------
    def _close(self, key: str, *, keep: bool = False) -> None:
        st = self._load()
        st["open"] = [k for k in st.get("open", []) if k != key]
        if keep and key not in st.get("kept", []):
            st.setdefault("kept", []).append(key)
        self._save(st)

    def keep(self, key: str) -> bool:
        self._close(key, keep=True)
        return True

    def forget(self, key: str) -> bool:
        """Remove the fact from the fact store and from the topic / profile files. True when it was found."""
        n = 0
        for p in topics.long_term_files(self.ws):
            n += topics.remove_facts(p, {key})
        store = FactStore(default_db(self.ws))
        try:
            n += store.forget(key)
            if topics.migrated(self.ws):
                topics.write_index(self.ws)
            store.sync(self.ws)
        finally:
            store.close()
        self._close(key)
        return n > 0

    def edit(self, key: str, new_text: str) -> bool:
        """Rewrite the fact everywhere (files, fact store); the corrected text counts as confirmed."""
        new_text = " ".join(new_text.split())[:500]
        if not new_text:
            return False
        n = sum(topics.replace_fact(p, key, new_text) for p in topics.long_term_files(self.ws))
        store = FactStore(default_db(self.ws))
        try:
            gone = store.forget(key)  # rows without a file (`remember`); the files are reindexed below
            if gone and not n:
                from ..memory.store import Fact

                store.add(Fact(new_text, "remember", self.clock().date().isoformat(), "profile", 1.0))
            if topics.migrated(self.ws):
                topics.write_index(self.ws)
            store.sync(self.ws)
        finally:
            store.close()
        self._close(key)
        self._close(topics.norm(new_text), keep=True)
        return bool(n or gone)

    # ---- card --------------------------------------------------------------------------------------
    def build(self, items: list[Item]) -> tuple[str, Card, dict[str, Any]]:
        shown = items[: self.cfg.max_facts]
        rows: list[CardRow] = []
        actions: dict[str, Any] = {}
        lines = []
        for it in shown:
            text = it.text if len(it.text) <= CLIP else it.text[: CLIP - 1] + "…"
            lines.append(f"- {text}")
            choice = durable_choices(
                {
                    f"keep:{it.id}": ("learned.keep", {"key": it.key}),
                    f"forget:{it.id}": ("learned.forget", {"key": it.key}),
                },
                ttl=TTL,
            )
            edit = durable("learned.edit", {"key": it.key}, ttl=TTL, once=False)
            actions.update(choice)
            actions[f"edit:{it.id}"] = edit
            rows.append(
                CardRow(
                    text,
                    f"#{it.id} · {it.date}",
                    [
                        CardButton("Keep", f"keep:{it.id}"),
                        CardButton("Edit", f"edit:{it.id}"),
                        CardButton("Forget", f"forget:{it.id}"),
                    ],
                )
            )
        more = len(items) - len(shown)
        n = len(items)
        card = Card(
            title="What Jarvis learned",
            subtitle=f"{n} new or changed fact{'s' if n != 1 else ''}",
            accent="attention",
            rows=rows,
            footer=(f"+{more} more: /learned. " if more else "") + "Edit: /learned edit <#id> <new text>",
        )
        return "What Jarvis learned:\n" + "\n".join(lines), card, actions

    def text(self, items: list[Item]) -> str:
        if not items:
            return "Nothing new learned since the last review."
        lines = [f"What Jarvis learned ({len(items)} new or changed):"]
        lines += [f"#{i.id} {i.text}" for i in items[: self.cfg.max_facts * 2]]
        lines.append(
            "Keep: /learned keep <#id> · Edit: /learned edit <#id> <new text> · Forget: /learned forget <#id>"
        )
        return "\n".join(lines)

    async def open(self) -> int:
        """Post the card now (for `/learned` and the weekly run); returns how many facts it shows."""
        items = self.pending()
        if not items or self.post is None:
            return 0
        text, card, actions = self.build(items)
        await self.post(text, card, actions)
        shown = items[: self.cfg.max_facts]
        st = self._load()
        st["open"] = sorted({*st.get("open", []), *(i.key for i in shown)})
        self._save(st)
        return len(shown)

    # ---- durable button handlers -------------------------------------------------------------------
    def register_actions(self) -> None:
        async def keep(p: dict[str, Any]) -> None:
            self.keep(str(p.get("key", "")))
            await self._say("Kept.")

        async def forget(p: dict[str, Any]) -> None:
            ok = self.forget(str(p.get("key", "")))
            await self._say("Forgotten." if ok else "Already gone.")

        async def edit(p: dict[str, Any]) -> None:
            key = str(p.get("key", ""))
            it = next((f for f in self._facts() if f.key == key), None)
            if it is None:
                await self._say("That fact is gone already.")
                return
            await self._say(f"Correct it with: /learned edit #{it.id} <new text>\nNow: {it.text}")

        register_action("learned.keep", keep)
        register_action("learned.forget", forget)
        register_action("learned.edit", edit)

    async def _say(self, text: str) -> None:
        if self.say is not None:
            await self.say(text)

    # ---- weekly run --------------------------------------------------------------------------------
    def due(self, now: datetime) -> bool:
        hh, mm = (int(x) for x in self.cfg.time.split(":"))
        if DAYS[now.weekday()] != self.cfg.day or (now.hour, now.minute) < (hh, mm):
            return False
        return self._load().get("last", "") != now.date().isoformat()

    async def review(self, now: datetime | None = None) -> bool:
        """The weekly pass. Held back (False, retried) while quiet hours or driving mode hold messages;
        otherwise posts the card (if any fact is new) and takes the new snapshot."""
        now = now or self.clock()
        if self.quiet is not None and self.quiet():
            return False
        posted = await self.open() > 0
        st = self._load()
        st["last"] = now.date().isoformat() if isinstance(now, datetime) else date.today().isoformat()
        st["snapshot"] = [f.key for f in self._facts()]
        self._save(st)
        return posted

    async def run(self, stop: asyncio.Event, every: float = 300.0) -> None:
        while not stop.is_set():
            try:
                if self.due(self.clock()):
                    await self.review()
            except Exception:
                log.exception("learned review failed")
            try:
                await asyncio.wait_for(stop.wait(), every)
            except TimeoutError:
                pass
