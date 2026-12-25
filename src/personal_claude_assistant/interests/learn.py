"""Learned interest suggestions (C7) and interest-aware small talk (I18). Everything here is local: no model
call, no network. Signals come from other features (Spotify top artists, memory facts, newsletter senders,
recurring calendar titles); each one is optional and a missing one is skipped silently. A candidate is
offered as a Yes / No / Never card, at most `learn_max_per_week` times a week. Only a name in a card or, for
small talk, at most three followed names in the prompt ever leave the machine."""

from __future__ import annotations

import json
import re
import time
from collections import Counter
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from .model import KINDS, Interest, clean_name, guess_kind, norm
from .store import InterestsStore

NO_DAYS = 90
"""A plain "No" hides the name for this long; "Never" forever."""
MIN_SCORE = 2.0
WEEK = 7 * 86400.0
SOURCE_WEIGHT = {"spotify": 3.0, "memory": 3.0, "mail": 1.0, "calendar": 0.7}
_GENERIC = {
    "meeting", "standup", "call", "lunch", "dinner", "breakfast", "arbeit", "work", "termin", "besprechung",
    "urlaub", "holiday", "sport", "training", "newsletter", "team", "birthday", "geburtstag", "focus",
    "admin", "support", "info", "service", "news", "noreply", "no-reply", "mail", "shop", "store", "update",
}  # fmt: skip
_FACT = re.compile(
    r"\b(?:likes?|loves?|is a fan of|fan of|follows?|mag|liebt|ist fan von|fan von|folgt)\s+"
    r"(?P<x>[A-ZÄÖÜ][\w.&'-]*(?:\s+[A-ZÄÖÜ][\w.&'-]*){0,3})"
)


@dataclass(frozen=True)
class Signal:
    name: str
    source: str
    weight: float = 0.0
    kind: str | None = None


@dataclass
class Candidate:
    name: str
    kind: str | None
    score: float
    sources: list[str]


Provider = Callable[[], Awaitable[list[Signal]]]


def usable(name: str) -> bool:
    n = clean_name(name)
    return 2 <= len(n) <= 60 and len(n.split()) <= 4 and norm(n) not in _GENERIC and not n.isdigit()


def from_facts(texts: list[str]) -> list[Signal]:
    """ "Sam likes Radiohead" style memory facts -> names (a capitalised phrase after a liking verb)."""
    out = []
    for t in texts:
        for m in _FACT.finditer(t or ""):
            if usable(m.group("x")):
                out.append(Signal(clean_name(m.group("x")), "memory", SOURCE_WEIGHT["memory"]))
    return out


def from_senders(names: list[str]) -> list[Signal]:
    """Sender display names of mails seen often (newsletters): a name 3+ times counts."""
    c = Counter(clean_name(n) for n in names if usable(n))
    return [Signal(n, "mail", SOURCE_WEIGHT["mail"] * min(2, k // 3)) for n, k in c.items() if k >= 3]


def from_titles(titles: list[str]) -> list[Signal]:
    """Calendar titles that recur (4+ times): weak on their own, they only add to another signal."""
    c = Counter(clean_name(t) for t in titles if usable(t))
    return [Signal(n, "calendar", SOURCE_WEIGHT["calendar"]) for n, k in c.items() if k >= 4]


def from_artists(names: list[str]) -> list[Signal]:
    return [Signal(clean_name(n), "spotify", SOURCE_WEIGHT["spotify"], "artist") for n in names if usable(n)]


def pick(signals: list[Signal], skip: Callable[[str], bool], limit: int) -> list[Candidate]:
    """Sum the weights per name, drop the skipped and weak ones, best first."""
    agg: dict[str, Candidate] = {}
    for s in signals:
        key = norm(s.name)
        if not key or skip(s.name):
            continue
        c = agg.setdefault(key, Candidate(s.name, s.kind, 0.0, []))
        c.score += s.weight
        c.kind = c.kind or s.kind
        if s.source not in c.sources:
            c.sources.append(s.source)
    ranked = sorted((c for c in agg.values() if c.score >= MIN_SCORE), key=lambda c: -c.score)
    return ranked[: max(0, limit)]


class Learner:
    """Rejection memory, the weekly cap and the pass over the providers."""

    def __init__(self, store: InterestsStore, providers: list[Provider], max_per_week: int = 3) -> None:
        self.store, self.providers, self.max_per_week = store, providers, max_per_week

    def reject(self, name: str, never: bool = False, now: float | None = None) -> None:
        self.store.set(f"learn:no:{norm(name)}", "never" if never else str(now or time.time()))

    def rejected(self, name: str, now: float | None = None) -> bool:
        v = self.store.get(f"learn:no:{norm(name)}")
        if v is None:
            return False
        if v == "never":
            return True
        return (now or time.time()) - float(v) < NO_DAYS * 86400

    def _offers(self, now: float) -> list[float]:
        try:
            xs = [float(x) for x in json.loads(self.store.get("learn:offers") or "[]")]
        except (ValueError, TypeError):
            xs = []
        return [x for x in xs if now - x < WEEK]

    def room(self, now: float | None = None) -> int:
        now = now or time.time()
        return max(0, self.max_per_week - len(self._offers(now)))

    def mark_offered(self, now: float | None = None) -> None:
        now = now or time.time()
        self.store.set("learn:offers", json.dumps([*self._offers(now), now]))

    def known(self, name: str, now: float | None = None) -> bool:
        """Tracked (active or muted), forgotten or rejected before."""
        return self.store.find(name) is not None or self.store.was_forgotten(name) or self.rejected(name, now)

    async def candidates(self, now: float | None = None) -> list[Candidate]:
        """Up to the remaining weekly allowance. A failing provider is skipped."""
        room = self.room(now)
        if room <= 0:
            return []
        signals: list[Signal] = []
        for p in self.providers:
            try:
                signals += await p()
            except Exception:  # noqa: S112 - an optional source must never break the pass
                continue
        return pick(signals, lambda name: self.known(name, now), room)


def guess(c: Candidate, known_teams: list[str] | None = None) -> str:
    return c.kind if c.kind in KINDS else guess_kind(c.name, known_teams)


# -- catalog matching: a cheap look-up in the existing sources before a card is shown -----------------
MAX_LOOKUPS = 4
"""Network look-ups per nightly pass (the stock check is local and free)."""


@dataclass(frozen=True)
class CatalogMatch:
    kind: str
    source_ids: dict[str, Any]


Lookup = Callable[[str], Awaitable[CatalogMatch | None]]


class Catalog:
    """Optional look-ups (team, show, stock); each returns a match with the source id, or None. They are the
    sources' cached search; only the public name goes out. A failing one is skipped."""

    def __init__(
        self,
        team: Lookup | None = None,
        show: Lookup | None = None,
        stock: Lookup | None = None,
        max_lookups: int = MAX_LOOKUPS,
    ) -> None:
        self.team, self.show, self.stock = team, show, stock
        self.max_lookups = max_lookups
        self.used = 0

    def begin(self) -> None:
        self.used = 0

    async def _try(self, fn: Lookup | None, name: str, network: bool = True) -> CatalogMatch | None:
        if fn is None or (network and self.used >= self.max_lookups):
            return None
        if network:
            self.used += 1
        try:
            return await fn(name)
        except Exception:
            return None

    async def match(self, c: Candidate, known_teams: list[str] | None = None) -> CatalogMatch | None:
        """Kind and source id for a candidate without a kind hint; None keeps the local guess."""
        if c.kind in KINDS:
            return None
        g = guess_kind(c.name, known_teams)
        if g == "stock":
            return await self._try(self.stock, c.name, network=False)
        if g == "team" and (m := await self._try(self.team, c.name)):
            return m
        if g in ("hobby", "tech", "league"):
            return None
        return await self._try(self.show, c.name)


# -- I18: small talk ------------------------------------------------------------------------------------
_KIND_WORDS: dict[str, tuple[str, ...]] = {
    "team": (
        "match",
        "game",
        "score",
        "spiel",
        "fussball",
        "fußball",
        "football",
        "soccer",
        "liga",
        "league",
    ),
    "artist": ("music", "song", "album", "band", "concert", "konzert", "musik", "playlist", "tour"),
    "author": ("book", "read", "novel", "buch", "lesen", "roman"),
    "game": ("game", "play", "gaming", "spiel", "zocken", "patch"),
    "show": ("show", "series", "episode", "film", "movie", "serie", "folge", "watch", "tv"),
    "stock": ("stock", "market", "crypto", "aktie", "aktien", "kurs", "börse", "boerse"),
    "tech": ("tech", "software", "gadget", "release"),
}
MAX_NAMES = 3


def relevant(items: list[Interest], text: str, today: Any, limit: int = MAX_NAMES) -> list[str]:
    """At most `limit` names of live (not muted, not forgotten) interests that fit `text`: the name or one of
    its words in the message, or a message word that belongs to the interest's kind. Local, no model."""
    low = (text or "").lower()
    words = set(re.findall(r"[\wäöüß]+", low))
    scored: list[tuple[float, str]] = []
    for it in items:
        if not it.live(today):
            continue
        s = 0.0
        if norm(it.name) in low:
            s = 3.0 + it.strength
        elif any(len(w) >= 4 and w in words for w in norm(it.name).split()):
            s = 1.5 + it.strength * 0.5
        elif words & set(_KIND_WORDS.get(it.kind, ())):
            s = it.strength * 0.5
        if s > 0:
            scored.append((s, it.name))
    scored.sort(key=lambda x: -x[0])
    return [n for _, n in scored[: min(limit, MAX_NAMES)]]


def context_line(names: list[str]) -> str | None:
    if not names:
        return None
    return (
        "[interests: " + ", ".join(names[:MAX_NAMES]) + " (user follows these; mention one only if it fits)]"
    )


# -- card text (EN / DE) --------------------------------------------------------------------------------
TEXTS: dict[str, dict[str, Any]] = {
    "en": {
        "title": "Follow {name}?",
        "body": "You seem to like {name} (seen in {why}). Add it to your interests?",
        "yes": "Yes",
        "no": "No",
        "never": "Never",
        "added": "Following {name}.",
        "foot": "Suggested locally from your own data; nothing was sent anywhere.",
        "src": {
            "spotify": "Spotify",
            "memory": "your notes",
            "mail": "your mail",
            "calendar": "your calendar",
        },
    },
    "de": {
        "title": "{name} folgen?",
        "body": "Du scheinst {name} zu mögen (gesehen in {why}). Zu deinen Interessen hinzufügen?",
        "yes": "Ja",
        "no": "Nein",
        "never": "Nie",
        "added": "Ich folge jetzt {name}.",
        "foot": "Lokal aus deinen eigenen Daten vorgeschlagen; nichts wurde versendet.",
        "src": {
            "spotify": "Spotify",
            "memory": "deinen Notizen",
            "mail": "deinen Mails",
            "calendar": "deinem Kalender",
        },
    },
}
