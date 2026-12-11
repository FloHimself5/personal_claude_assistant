"""Notes service: quick notes, the daily journal line, full-text search, and the optional evening prompt.

The prompt is a nudge through the notice gate (quiet hours, tiers, digests apply). The next plain message
within `window_hours` is taken as the answer (an intercept); "skip" drops it. Nothing here calls a model."""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Awaitable, Callable
from datetime import datetime
from typing import Any

from .store import JOURNAL, Note, NotesStore

log = logging.getLogger("assistant")

PROMPT_EN = "One line about today?"
PROMPT_DE = "Eine Zeile zu heute?"
SKIP_WORDS = {"skip", "nein", "no", "nope", "später", "spaeter", "later", "-", "."}
NOTE_PREFIX = re.compile(r"^\s*(?:note|notiz|notiere|notier|merke?)\s*:\s*(?P<t>.+)$", re.I | re.S)
Post = Callable[[str, str], Awaitable[None]]
"""(text, title): posted as a nudge."""


def snippet(n: Note, width: int = 140) -> str:
    one = " ".join(n.text.split())
    one = one if len(one) <= width else one[: width - 1] + "…"
    return f"{'[journal] ' if n.kind == JOURNAL else ''}{n.day}: {one}"


class NotesService:
    def __init__(
        self,
        store: NotesStore,
        post: Post | None = None,
        *,
        journal_enabled: bool = False,
        journal_time: str = "21:00",
        window_hours: float = 4.0,
        lang: str = "en",
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.store, self.post = store, post
        self.journal_enabled, self.window_s = journal_enabled, window_hours * 3600
        h, m = journal_time.split(":")
        self.at = (int(h), int(m))
        self.lang = lang
        self.clock = clock or (lambda: datetime.now().astimezone())

    # -- notes -------------------------------------------------------------------------------
    def add(self, text: str) -> Note:
        now = self.clock()
        return self.store.add(text, now.timestamp(), f"{now:%Y-%m-%d}")

    def search(self, q: str, limit: int = 20) -> list[Note]:
        return self.store.search(q, limit)

    def search_text(self, q: str, limit: int = 8) -> str:
        hits = self.search(q, limit)
        if not hits:
            return f"Nothing found in your notes or journal for '{q.strip()}'."
        return "\n".join(f"- {snippet(n, 300)}" for n in hits)

    # -- journal -----------------------------------------------------------------------------
    def journal_add(self, text: str, day: str | None = None) -> Note:
        now = self.clock()
        return self.store.journal_set(day or f"{now:%Y-%m-%d}", text, now.timestamp())

    def pending(self) -> bool:
        raw = self.store.meta("pending_until")
        return bool(raw) and self.clock().timestamp() < float(raw)

    async def check(self) -> bool:
        """Post today's prompt once, from the configured time on (not when today's entry already exists)."""
        if not self.journal_enabled or self.post is None:
            return False
        now = self.clock()
        day = f"{now:%Y-%m-%d}"
        if (now.hour, now.minute) < self.at or self.store.meta("prompted") == day:
            return False
        self.store.set_meta("prompted", day)
        if self.store.journal(day) is not None:
            return False
        await self.post(PROMPT_DE if self.lang == "de" else PROMPT_EN, "Journal")
        self.store.set_meta("pending_until", str(now.timestamp() + self.window_s))
        return True

    async def intercept(self, msg: Any) -> str | None:
        """The answer to the evening prompt: the next plain message while one is open."""
        if not self.pending():
            return None
        text = (msg.text or "").strip()
        if not text or text.startswith("/"):
            return None
        self.store.set_meta("pending_until", "")
        de = self.lang == "de"
        if text.lower().strip(" .!") in SKIP_WORDS:
            return "Ok, heute kein Eintrag." if de else "OK, no entry today."
        self.journal_add(text)
        return "Im Tagebuch gespeichert." if de else "Saved to your journal."

    async def run(self, stop: asyncio.Event, every: float = 60.0) -> None:
        while not stop.is_set():
            try:
                await self.check()
            except Exception:
                log.exception("notes: journal prompt failed")
            try:
                await asyncio.wait_for(stop.wait(), every)
            except TimeoutError:
                pass
