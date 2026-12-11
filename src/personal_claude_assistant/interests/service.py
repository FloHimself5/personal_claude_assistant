"""The interests service: CRUD, polling the sources, ranking "For you", the confirm card and "why".

Everything stays local (interests.db). Sources only receive the interest's public name or id. No push
notifications: results go to the brief ("For you"), the app's My day and the `/interests` list."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta, tzinfo
from typing import Any

from ..config import InterestsConfig
from ..core.actions import durable_choices, register_action
from ..core.autonomy import ActionKind, register_kind
from ..core.autonomy_service import autonomy
from ..core.interfaces import Card, CardButton, CardSection, Channel, send_with_actions
from .learn import TEXTS as LEARN_TEXTS
from .learn import guess as learn_guess
from .model import DEFAULT_WATCH, KINDS, STRENGTH, Event, Interest, clean_name, guess_kind, norm
from .score import RULES, Score, score
from .sources.base import Poller, Source
from .store import InterestsStore

log = logging.getLogger("assistant")

TTL = 7 * 86400.0
SUGGEST_KIND = "interests.suggest"
register_kind(ActionKind(SUGGEST_KIND, reversible=True, harmless=True, max_level="ask", default_level="ask",
                         title="Suggest interests learned from your own data", max_per_day=3))  # fmt: skip
FOR_YOU_ONLY = ("move", "high52", "low52")
"""Market events go to For you only, never to My day."""


def spoils(it: Interest, e: Event) -> bool:
    return bool(it.spoiler and e.type == "result")


@dataclass
class Pick:
    interest: Interest
    event: Event
    score: Score

    @property
    def hidden(self) -> bool:
        """Spoiler guard (I7): a flagged interest's result never shows its score outside the app's reveal."""
        return spoils(self.interest, self.event)

    def line(self) -> str:
        title = self.event.title
        if self.interest.spoiler and (sp := self.event.payload.get("spoiler_title")):
            title = str(sp)
        elif self.interest.spoiler and self.event.type == "result":
            title = f"{self.interest.name}: result is in."
        if self.hidden:
            title = str(self.event.payload.get("spoiler_title") or f"{self.interest.name}: Result available")
        return f"{KINDS.get(self.interest.kind, self.interest.kind).split(' /')[0]} · {title}"

    def as_dict(self) -> dict[str, Any]:
        return {
            "interest_id": self.interest.id, "interest": self.interest.name, "kind": self.interest.kind,
            "type": self.event.type, "title": self.line(), "ts": self.event.ts, "url": self.event.url,
            "source": self.event.source, **self.score.as_dict(),
            "spoiler": self.hidden,
            **({"full_title": self.event.title} if self.hidden else {}),
        }  # fmt: skip


class InterestsService:
    def __init__(
        self,
        store: InterestsStore,
        cfg: InterestsConfig | None = None,
        sources: list[Source] | None = None,
        channels: dict[str, Channel] | None = None,
        tz: tzinfo | None = None,
        known_teams: list[str] | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.store, self.cfg = store, cfg or InterestsConfig()
        self.channels = channels or {}
        self.tz = tz
        self.known_teams = list(known_teams or [])
        self.clock = clock or (lambda: datetime.now(self.tz).astimezone())
        self.poller = Poller(sources or [], clock=lambda: self.clock().timestamp())
        self._lock = asyncio.Lock()
        self.live: Any = None  # LiveTracker, set by the feature (needs the football client)
        self.learner: Any = None  # learn.Learner, set by the feature when interests.learn_enabled
        self.catalog: Any = (
            None  # learn.Catalog (cheap source look-ups for the suggestions), set by the feature
        )
        self.notify: Any = None  # core/notify.Notify for the suggestion cards
        self.lang: Callable[[], str] = lambda: "en"
        register_action("interests.add", self._add_stored)
        register_action("interests.cycle", self._cycle_stored)
        register_action("interests.forget", self._forget_stored)
        register_action("interests.dismiss", self._dismiss)
        register_action("interests.learn_yes", self._learn_yes)
        register_action("interests.learn_no", self._learn_no)
        register_action("interests.learn_never", self._learn_never)

    def today(self) -> date:
        return self.clock().date()

    # -- CRUD -----------------------------------------------------------------------------------------
    def add(
        self, name: str, kind: str | None = None, strength: int = 2, origin: str = "said", **kw: Any
    ) -> Interest:
        kind = kind if kind in KINDS else guess_kind(name, self.known_teams)
        kw.setdefault("watch_for", DEFAULT_WATCH.get(kind, []))
        return self.store.add(name, kind, strength, origin=origin, **kw)

    def resolve(self, ref: str | int) -> Interest | None:
        if isinstance(ref, int) or str(ref).isdigit():
            if (it := self.store.get_interest(int(ref))) is not None:
                return it
        return self.store.find(str(ref))

    def mute(self, iid: int, days: int = 7) -> Interest | None:
        until = (self.today() + timedelta(days=max(1, days) - 1)).isoformat()
        return self.store.update(iid, status="muted", muted_until=until)

    def unmute(self, iid: int) -> Interest | None:
        return self.store.update(iid, status="active", muted_until=None)

    def forget(self, iid: int) -> Interest | None:
        return self.store.forget(iid)

    def set_shared(self, ref: str | int, shared: bool) -> Interest | None:
        """Flag a local interest as shared with the partner (scope "us") or back to mine ("me")."""
        it = self.resolve(ref)
        if it is None:
            return None
        scope = "us" if shared else "me"
        return it if it.scope == scope else self.store.update(it.id, scope=scope)

    def sync_shared(self, keys: set[str]) -> int:
        """Scope follows the us module: names in `keys` become "us", all others revert to "me"."""
        wanted = {" ".join(k.lower().split()) for k in keys}
        n = 0
        for it in self.store.all():
            want = "us" if norm(it.name) in wanted else "me"
            if it.scope != want:
                self.store.update(it.id, scope=want)
                n += 1
        return n

    def active(self) -> list[Interest]:
        today = self.today()
        return [i for i in self.store.all() if i.live(today)]

    def list_text(self) -> str:
        rows = self.store.all()
        if not rows:
            return "No interests yet. Say “I like <something>” or `/interests add <name>`."
        today = self.today()
        out = ["**Your interests**"]
        for i in rows:
            st = i.effective_status(today)
            extra = (
                f" · muted until {i.muted_until}"
                if st == "muted"
                else " · suggested"
                if st == "suggested"
                else ""
            )
            spoil = " · spoiler-free" if i.spoiler else ""
            out.append(
                f"{i.id}. {i.name} — {KINDS.get(i.kind, i.kind)}, "
                f"{STRENGTH.get(i.strength, '')}{extra}{spoil}"
            )
        out.append("`/interests mute <name> [days]` · `/interests forget <name>` · `/interests why <name>`")
        return "\n".join(out)

    # -- polling + ranking ----------------------------------------------------------------------------
    async def poll(self, force: bool = False) -> int:
        """Run the due sources over the active interests; returns the number of new events."""
        async with self._lock:
            now = self.clock()
            events = await self.poller.run(self.active(), now, force=force)
            self.store.purge(self.cfg.dedupe_days, now.timestamp())
            return self.store.put_events(events) if events else 0

    async def run(self, stop: asyncio.Event) -> None:
        while not stop.is_set():
            try:
                await self.poll()
            except Exception:
                log.exception("interests: poll failed")
            try:
                await asyncio.wait_for(stop.wait(), self.cfg.poll_minutes * 60)
            except TimeoutError:
                pass

    def ranked(self, *, include_shown: bool = False, kinds: tuple[str, ...] | None = None) -> list[Pick]:
        """Candidates at or above the threshold, best first. Shown on an earlier day = deduped (30 days);
        shown today = still eligible (the brief may be built twice in a morning)."""
        now = self.clock()
        today = now.date().isoformat()
        by_id = {i.id: i for i in self.active()}
        out: list[Pick] = []
        for e in self.store.events():
            it = by_id.get(e.interest_id)
            if it is None or (kinds and it.kind not in kinds):
                continue
            day = self.store.shown_day(e.key)
            if day and day != today and not include_shown:
                continue
            s = score(it, e, now.timestamp())
            if s.value >= self.cfg.threshold:
                out.append(Pick(it, e, s))
        out.sort(key=lambda p: (-p.score.value, -p.event.ts))
        return out

    def for_you(self, mark: bool = True) -> list[Pick]:
        """The brief's block: at most `max_for_you`, one item per interest, best first."""
        picks: list[Pick] = []
        seen: set[int] = set()
        for p in self.ranked():
            if p.interest.id in seen:
                continue
            seen.add(p.interest.id)
            picks.append(p)
            if len(picks) >= self.cfg.max_for_you:
                break
        if mark and picks:
            self.store.mark_shown([p.event.key for p in picks], self.today().isoformat())
        return picks

    def today_items(self, now: datetime) -> list[dict[str, Any]]:
        """My day: today's events (or found today) that scored high; no notification."""
        day = now.date()
        out: list[dict[str, Any]] = []
        live_ids: set[int] = set()
        if self.live is not None:
            out = self.live.items({i.id: i for i in self.active()})
            live_ids = {int(x["interest_id"]) for x in out}
        for p in self.ranked(include_shown=True):
            if p.interest.id in live_ids and p.event.type.startswith("match"):
                continue  # the live card replaces "play today"
            if p.event.type in FOR_YOU_ONLY:
                continue
            when = datetime.fromtimestamp(p.event.ts, self.tz)
            if p.score.value < self.cfg.today_threshold or when.date() != day:
                continue
            out.append({
                "time": when.isoformat() if p.event.type.startswith("match") else None,
                "kind": "interest", "title": p.line(), "detail": f"For you · {p.interest.name}",
                "done": False, "interest_id": p.interest.id, "spoiler": p.hidden,
                **({"full_title": p.event.title} if p.hidden else {}),
            })  # fmt: skip
        from .watch import watch_tonight

        return out[:3] + watch_tonight(self, now)
        return out[:4]

    async def run_live(self, stop: asyncio.Event) -> None:
        """Match-day loop: a local check every `live_poll_seconds`; the network only inside a match window."""
        while not stop.is_set() and self.live is not None:
            try:
                await self.live.tick(self.clock())
            except Exception:
                log.exception("interests: live tick failed")
            try:
                await asyncio.wait_for(stop.wait(), self.cfg.live_poll_seconds)
            except TimeoutError:
                pass

    def why(self, iid: int) -> dict[str, Any] | None:
        it = self.store.get_interest(iid)
        if it is None:
            return None
        now = self.clock().timestamp()
        items = []
        for e in sorted(self.store.events(iid), key=lambda e: -e.ts):
            s = score(it, e, now)
            hide = spoils(it, e)
            items.append({
                "type": e.type, "title": f"{it.name}: Result available" if hide else e.title,
                "spoiler": hide, **({"full_title": e.title} if hide else {}),
                "ts": e.ts, "source": e.source, "url": e.url,
                **s.as_dict(), "passes": s.value >= self.cfg.threshold, "shown": self.store.shown_day(e.key),
            })  # fmt: skip
        return {
            "interest": it.as_dict(self.today()),
            "rule": RULES.format(thr=self.cfg.threshold, n=self.cfg.max_for_you),
            "sources": [s.name for s in self.poller.for_kind(it.kind)],
            "events": items,
        }

    def why_text(self, ref: str) -> str:
        it = self.resolve(ref)
        w = self.why(it.id) if it else None
        if w is None:
            return f"No interest called “{ref}”."
        lines = [f"**{w['interest']['name']}**: {w['rule']}"]
        lines.append("Sources: " + (", ".join(w["sources"]) or "none yet for this kind"))
        for e in w["events"][:5]:
            mark = "✓" if e["passes"] else "·"
            lines.append(
                f"{mark} {e['title']} — {e['score']} = {e['strength']} × {e['weight']} × {e['freshness']}"
                f" × {e['nearness']}"
            )
        if not w["events"]:
            lines.append("Nothing found yet.")
        return "\n".join(lines)

    # -- the confirm card -----------------------------------------------------------------------------
    def draft(self, name: str, kind: str | None = None, strength: int = 2) -> dict[str, Any]:
        name = clean_name(name)
        kind = kind if kind in KINDS else guess_kind(name, self.known_teams)
        return {"name": name, "kind": kind, "strength": max(1, min(3, strength))}

    async def propose(self, channel: Channel, chat_id: str, draft: dict[str, Any]) -> None:
        """One confirm card: Add / Not now, plus Kind and Strength buttons that re-post it changed."""
        base = {"channel": getattr(channel, "name", ""), "chat_id": chat_id, **draft}
        kind, strength = draft["kind"], int(draft["strength"])
        existing = self.store.find(draft["name"])

        async def add_live() -> None:
            await self._add_stored(base)

        keys = list(KINDS)
        nxt_kind = keys[(keys.index(kind) + 1) % len(keys)]
        nxt_str = strength % 3 + 1
        choices: dict[str, Any] = {
            "Add": ("interests.add", base, add_live),
            f"Kind: {KINDS[nxt_kind].split(' /')[0]}": ("interests.cycle", {**base, "kind": nxt_kind}),
            f"Strength: {STRENGTH[nxt_str]}": ("interests.cycle", {**base, "strength": nxt_str}),
            "Not now": ("interests.dismiss", {}),
        }
        actions = durable_choices(choices, ttl=TTL)
        what = f"{draft['name']} — {KINDS[kind]}, {STRENGTH[strength]}"
        lead = "Update your interest?" if existing else "Follow this?"
        text = f"{lead}\n{what}\nI'll put what matters into your morning brief (For you). Nothing is pushed."
        card = Card(
            title=lead,
            subtitle=what,
            sections=[CardSection("Watching for", [", ".join(DEFAULT_WATCH.get(kind, []))])],
            buttons=[CardButton(k) for k in actions],
            footer="Kept locally; sources only ever get the public name.",
        )
        await send_with_actions(channel, chat_id, text, actions, card=card, once=True)

    async def propose_forget(self, channel: Channel, chat_id: str, it: Interest) -> None:
        p = {"channel": getattr(channel, "name", ""), "chat_id": chat_id, "id": it.id}

        async def live() -> None:
            await self._forget_stored(p)

        actions = durable_choices(
            {"Forget": ("interests.forget", p, live), "Keep": ("interests.dismiss", {})}
        )
        text = f"Forget {it.name}? Its saved events go too."
        card = Card(title=f"Forget {it.name}?", subtitle="Its saved events are deleted at once.",
                    buttons=[CardButton(k) for k in actions])  # fmt: skip
        await send_with_actions(channel, chat_id, text, actions, card=card, once=True)

    def _chat(self, p: dict[str, Any]) -> tuple[Channel | None, str]:
        return self.channels.get(str(p.get("channel", ""))), str(p.get("chat_id", ""))

    async def _say(self, p: dict[str, Any], text: str) -> None:
        ch, chat = self._chat(p)
        if ch is not None and chat:
            await send_with_actions(ch, chat, text)

    async def _add_stored(self, p: dict[str, Any]) -> None:
        it = self.add(str(p["name"]), str(p["kind"]), int(p["strength"]), origin="said")
        await self._say(p, f"Following {it.name} ({KINDS[it.kind]}, {STRENGTH[it.strength]}).")

    async def _cycle_stored(self, p: dict[str, Any]) -> None:
        ch, chat = self._chat(p)
        if ch is not None:
            await self.propose(ch, chat, {"name": p["name"], "kind": p["kind"], "strength": p["strength"]})

    async def _forget_stored(self, p: dict[str, Any]) -> None:
        it = self.forget(int(p["id"]))
        await self._say(p, f"Forgot {it.name}." if it else "Already gone.")

    async def _dismiss(self, p: dict[str, Any]) -> None:
        return None

    # -- learned suggestions (C7) ---------------------------------------------------------------------
    def _t(self) -> dict[str, Any]:
        return LEARN_TEXTS.get(self.lang(), LEARN_TEXTS["en"])

    async def suggest(self, now: float | None = None) -> int:
        """One pass: offer up to the weekly allowance as Yes / No / Never cards. Returns how many."""
        if self.learner is None or self.notify is None:
            return 0
        auto = autonomy()
        if auto is not None and not auto.policy.decide(SUGGEST_KIND).allowed:
            return 0
        sent = 0
        if self.catalog is not None:
            self.catalog.begin()
        for c in await self.learner.candidates(now):
            kind = learn_guess(c, self.known_teams)
            found = await self.catalog.match(c, self.known_teams) if self.catalog is not None else None
            t = self._t()
            p: dict[str, Any] = {"name": c.name, "kind": kind, "strength": 2}
            if found is not None:
                p["kind"] = kind = found.kind
                p["source_ids"] = found.source_ids
            actions = durable_choices(
                {
                    t["yes"]: ("interests.learn_yes", p),
                    t["no"]: ("interests.learn_no", p),
                    t["never"]: ("interests.learn_never", p),
                },
                ttl=TTL,
            )
            why = ", ".join(t["src"].get(x, x) for x in c.sources)
            body = t["body"].format(name=c.name, why=why)
            card = Card(
                title=t["title"].format(name=c.name),
                subtitle=KINDS[kind],
                sections=[CardSection("", [body])],
                buttons=[CardButton(k) for k in actions],
                footer=t["foot"],
            )  # fmt: skip
            try:
                ids = await self.notify.send(
                    body, actions, card=card, once=True, kind="nudge", tier="for_you", open="interests",
                    title=card.title,
                )  # fmt: skip
            except Exception:
                log.exception("interests: suggestion card not sent")
                continue
            if ids:
                self.learner.mark_offered(now)
                self.learner.reject(c.name, now=now)  # unanswered counts as "not now" for a while
                sent += 1
        return sent

    async def _learn_yes(self, p: dict[str, Any]) -> None:
        ids = p.get("source_ids")
        extra = {"source_ids": ids} if isinstance(ids, dict) and ids else {}
        it = self.add(str(p["name"]), str(p["kind"]), int(p.get("strength", 2)), origin="learned", **extra)
        if self.notify is not None:
            await self.notify.send(self._t()["added"].format(name=it.name), kind="report", tier="for_you")

    async def _learn_no(self, p: dict[str, Any]) -> None:
        if self.learner is not None:
            self.learner.reject(str(p["name"]))

    async def _learn_never(self, p: dict[str, Any]) -> None:
        if self.learner is not None:
            self.learner.reject(str(p["name"]), never=True)

    async def run_learn(self, stop: asyncio.Event) -> None:
        """Checks hourly; runs the local pass once per night (03:00 or later, once a day)."""
        while not stop.is_set():
            now = self.clock()
            day = now.date().isoformat()
            if now.hour >= 3 and self.store.get("learn:day") != day:
                self.store.set("learn:day", day)
                try:
                    await self.suggest(now.timestamp())
                except Exception:
                    log.exception("interests: learn pass failed")
            try:
                await asyncio.wait_for(stop.wait(), 3600)
            except TimeoutError:
                pass

    # -- football (C5) --------------------------------------------------------------------------------
    def seed_football(self, teams: list[Any]) -> list[Interest]:
        """First start: one `team` interest (big fan, imported) per configured club; never again after."""
        if self.store.get("seeded:football") or not teams:
            return []
        out = []
        for t in teams:
            if self.store.find(t.team) is None and not self.store.was_forgotten(t.team):
                out.append(
                    self.add(t.team, "team", 3, origin="imported",
                             source_ids={"openligadb": {"leagues": list(t.leagues)}})
                )  # fmt: skip
        self.store.set("seeded:football", str(time.time()))
        return out

    def folds_football(self) -> bool:
        """The brief's Football section moves into "For you" once a team interest exists (muted ones too)."""
        return self.cfg.fold_football and any(i.kind == "team" for i in self.store.all())

    def football_teams(self) -> list[Interest]:
        return [i for i in self.active() if i.kind == "team"]
