"""Inside jokes: add/find/random/edit/delete, relevance for a chat turn, quiet notices to the other members.

Privacy: the model only ever sees the jokes a tool call returns or the at most ``MAX_CONTEXT`` jokes whose
title/tags match the user's current message (never the whole list)."""

from __future__ import annotations

import asyncio
import logging
import random
import re
import time
from collections.abc import Awaitable, Callable
from datetime import date, datetime, timedelta

from ..core.notify import NOTICE_RETRY
from .store import MAX_STORY, MAX_TITLE, Joke, JokeStore, words

log = logging.getLogger(__name__)

MAX_CONTEXT = 2
REPEAT_DAYS = 7
MIN_WORD = 4
STOPWORDS = frozenset(
    "this that with have from what when where which will would could should there their about just "
    "dass eine einen einem einer nicht auch aber oder wenn dann doch noch schon mein dein sein "
    "wird wurde habe haben kann mach machen heute morgen jetzt hier mal ".split()
)
SERIOUS = re.compile(
    r"\b(error|errors|fehler|exception|crash\w*|alert|alarm|warning|warnung|health|gesundheit|doctor|arzt|"
    r"krank\w*|sick|pain|schmerz\w*|hospital|krankenhaus|money|geld|bank|payment|zahlung|rechnung|invoice|"
    r"tax|steuer\w*|debt|schulden|bewerbung\w*|application|interview|vorstellungsgespr\w*|safety|"
    r"sicherheit|emergency|notfall|unfall|accident|died|dead|death|tod|gestorben|funeral|beerdigung|"
    r"bad news|schlechte nachricht\w*|approve|approval|genehmig\w*|freigeben|freigabe|urgent|dringend|"
    r"sad|traurig|worried|sorge|sorgen|angst)\b",
    re.IGNORECASE,
)
NEGATIVE = re.compile(
    r"(not now|stop (with )?the jokes|no more jokes|no jokes|enough (with )?(the )?jokes|keine witze|"
    r"nicht jetzt|h(ö|oe)r auf mit (den )?(witzen|insidern)|lass die witze|genug (der )?witze)",
    re.IGNORECASE,
)
Post = Callable[[str], Awaitable[None]]


def _clean_date(value: str | None) -> str:
    v = (value or "").strip()
    if not v:
        return ""
    try:
        return date.fromisoformat(v).isoformat()
    except ValueError as e:
        raise ValueError(f"bad date {value!r}; use YYYY-MM-DD") from e


def _check(title: str, story: str) -> tuple[str, str]:
    title, story = " ".join(title.split()), story.strip()
    if not title:
        raise ValueError("the joke needs a title (the punchline or catchphrase)")
    if len(title) > MAX_TITLE or len(story) > MAX_STORY:
        raise ValueError(f"too long (title {MAX_TITLE}, story {MAX_STORY} characters)")
    return title, story


def describe(j: Joke, with_story: bool = True) -> str:
    bits = [f"#{j.id} {j.title}"]
    if j.tags:
        bits.append("[" + ", ".join(j.tag_list()) + "]")
    if j.date_origin:
        bits.append(f"({j.date_origin})")
    line = " ".join(bits)
    if with_story and j.story:
        line += f" - {j.story}"
    return line


class JokeService:
    def __init__(
        self,
        store: JokeStore,
        me: str = "",
        person: str = "",
        members: dict[str, str] | None = None,
        post: Post | None = None,
        poll_seconds: float = 10.0,
        repeat_days: float = REPEAT_DAYS,
        per_replies: int = 10,
        per_day: int = 2,
        min_score: int = 1,
    ) -> None:
        self.per_replies, self.per_day, self.min_score = per_replies, per_day, min_score
        self.replies: dict[str, int] = {}
        """Chat key -> assistant replies since the last joke reference there (absent: budget open)."""
        self.store = store
        self.me = me
        self.person = person or me.capitalize()
        self.members = dict(members or {})
        """Member instance name -> person name (this instance included)."""
        self.post = post
        self.poll_seconds = poll_seconds
        self.repeat_days = repeat_days
        self._notices_after = 0.0  # monotonic; later after one that reached no channel

    # -- crud ----------------------------------------------------------------------------------
    def add(
        self,
        title: str,
        story: str = "",
        tags: str | list[str] | None = None,
        date_origin: str | None = None,
        people: str = "",
    ) -> Joke:
        title, story = _check(title, story)
        j = self.store.add(title, story, self.person, _clean_date(date_origin), tags, people.strip())
        for name in self.members:
            if name != self.me:
                self.store.add_notice(name, f"😄 {self.person} saved a new inside joke: {j.title}")
        return j

    def edit(self, jid: int, **fields: str | list[str] | None) -> Joke:
        cur = self.store.get(jid)
        if cur is None:
            raise LookupError(f"no joke #{jid}")
        given = {k: v for k, v in fields.items() if v is not None}
        if "date" in given:
            given["date_origin"] = _clean_date(str(given.pop("date")))
        if "title" in given or "story" in given:
            t, s = _check(str(given.get("title", cur.title)), str(given.get("story", cur.story)))
            given["title"], given["story"] = t, s
        j = self.store.update(jid, **given)
        assert j is not None
        return j

    def delete(self, jid: int) -> Joke:
        j = self.store.get(jid)
        if j is None:
            raise LookupError(f"no joke #{jid}")
        self.store.delete(jid)
        return j

    def find(self, query: str, limit: int = 5) -> list[Joke]:
        """FTS over title/story/tags plus an exact tag match, best first."""
        out = {j.id: j for j in self.store.by_tag(query.strip())}
        for j in self.store.find(query, limit):
            out.setdefault(j.id, j)
        return list(out.values())[:limit]

    def random(self, tag: str = "", now: float | None = None) -> Joke | None:
        pool = self.store.by_tag(tag) if tag.strip() else self.store.all()
        if not pool:
            return None
        now = now or time.time()
        fresh = [j for j in pool if self._fresh(j, now)]
        j = random.choice(fresh or pool)
        self.store.mark_used(j.id, now)
        return j

    # -- using them with taste -----------------------------------------------------------------
    def _fresh(self, j: Joke, now: float) -> bool:
        return j.last_used is None or now - j.last_used >= self.repeat_days * 86400

    def relevant(self, text: str, now: float | None = None, min_score: int = 1) -> list[Joke]:
        """At most ``MAX_CONTEXT`` jokes whose title/tags share >= ``min_score`` words with ``text`` and were
        not used in the last ``repeat_days``, less-used first. Does not count as a use."""
        now = now or time.time()
        ws = [w for w in dict.fromkeys(words(text)) if len(w) >= MIN_WORD and w not in STOPWORDS]
        if not ws:
            return []
        picked: list[Joke] = []
        for j in self.store.find(" ".join(ws), 10):
            if not self._fresh(j, now):
                continue
            jw = {w for w in words(j.title + " " + j.tags.replace(",", " ")) if len(w) >= MIN_WORD}
            score = sum(any(a == b or a.startswith(b) or b.startswith(a) for b in jw) for a in ws)
            if score >= min_score:
                picked.append(j)
        picked.sort(key=lambda j: j.use_count)
        return picked[:MAX_CONTEXT]

    # -- budget, mood, pause ---------------------------------------------------------------------
    def _midnight(self, now: float) -> float:
        d = datetime.fromtimestamp(now)
        return d.replace(hour=0, minute=0, second=0, microsecond=0).timestamp()

    def pause_today(self, now: float | None = None) -> None:
        now = now or time.time()
        self.store.set_pause(
            self.me, (datetime.fromtimestamp(self._midnight(now)) + timedelta(days=1)).timestamp()
        )

    def paused(self, now: float | None = None) -> bool:
        return self.store.paused_until(self.me) > (now or time.time())

    def note_reply(self, chat: str) -> None:
        """An assistant reply was posted in ``chat`` (counts toward ``per_replies``)."""
        self.replies[chat] = self.replies.get(chat, self.per_replies) + 1

    def budget_ok(self, chat: str, now: float | None = None) -> bool:
        now = now or time.time()
        if self.replies.get(chat, self.per_replies) < self.per_replies:
            return False
        return self.store.uses_since(self.me, self._midnight(now)) < self.per_day

    def context_line(self, text: str, chat: str = "", now: float | None = None) -> str | None:
        """The turn-context line for a casual user message, or None (paused, serious topic, budget used up,
        nothing relevant). A returned line counts as a use (logged for the budget)."""
        now = now or time.time()
        if NEGATIVE.search(text):
            self.pause_today(now)
            return None
        if self.paused(now) or SERIOUS.search(text) or not self.budget_ok(chat, now):
            return None
        js = self.relevant(text, now, self.min_score)[:1]
        if not js:
            return None
        for j in js:
            self.store.mark_used(j.id, now)
            self.store.log_use(self.me, chat, j.id, now)
        self.replies[chat] = 0
        items = "; ".join(
            f'"{j.title}"'
            + (f" (origin: {j.story[:160]})" if j.story else "")
            + (f" [{j.people}]" if j.people else "")
            for j in js
        )
        return (
            f"[inside jokes that may fit this message: {items}. Reference at most one, only if it "
            "genuinely fits: one light nod woven in (a word, a callback, a wink), never explain the joke; "
            "otherwise ignore it.]"
        )

    def throwback_line(self, now: float | None = None) -> str | None:
        now = now or time.time()
        old = [j for j in self.store.all() if now - j.created >= 14 * 86400 and self._fresh(j, now)]
        if not old:
            return None
        j = random.choice(old)
        self.store.mark_used(j.id, now)
        return f"😄 Remember when… {j.title}" + (f" ({j.story[:120]})" if j.story else "")

    def closing_joke(self, now: float | None = None) -> str | None:
        """One inside joke for the briefing's closing line (the briefing caps it at one a week)."""
        now = now or time.time()
        if self.paused(now):
            return None
        old = [j for j in self.store.all() if now - j.created >= 14 * 86400 and self._fresh(j, now)]
        return f"Remember when… {random.choice(old).title}" if old else None

    # -- commands --------------------------------------------------------------------------------
    async def command(self, _msg: object, arg: str) -> str:
        arg = arg.strip()
        verb, _, rest = arg.partition(" ")
        if verb == "pause":
            if rest.strip() == "off":
                self.store.set_pause(self.me, None)
                return "Jokes in my replies: back on."
            self.pause_today()
            return "No inside jokes in my replies for the rest of today."
        if verb == "random":
            j = self.random(rest)
            return describe(j) if j else "No jokes yet."
        if verb == "add":
            title, _, story = rest.partition("|")
            try:
                j = self.add(title, story)
            except ValueError as e:
                return f"Error: {e}"
            return f"Saved: {describe(j)}"
        if arg:
            found = self.find(arg)
            return "\n".join(describe(j) for j in found) if found else "No match."
        recent = self.store.recent(10)
        if not recent:
            return "No inside jokes yet. /jokes add <punchline> | <how it started>"
        return "\n".join(describe(j, with_story=False) for j in recent)

    # -- quiet notices to the other members --------------------------------------------------
    async def deliver_notices(self) -> int:
        if self.post is None:
            return 0
        n = 0
        for nid, text in self.store.pending_notices(self.me):
            try:
                await self.post(text)
            except Exception as e:  # noqa: BLE001 - it stays pending
                log.warning("jokes: notice not delivered, trying again later (%s: %s)", type(e).__name__, e)
                self._notices_after = time.monotonic() + NOTICE_RETRY
                break
            self.store.mark_delivered(nid)
            n += 1
        return n

    async def run(self, stop: asyncio.Event) -> None:
        while not stop.is_set():
            try:
                if time.monotonic() >= self._notices_after:
                    await self.deliver_notices()
            except Exception:  # noqa: BLE001
                log.exception("jokes: poll failed")
            try:
                await asyncio.wait_for(stop.wait(), self.poll_seconds)
            except TimeoutError:
                pass
