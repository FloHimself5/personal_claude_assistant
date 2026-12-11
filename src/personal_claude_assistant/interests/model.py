"""What an interest is: kinds, the Interest row, a source Event, and the local kind/strength guess."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from typing import Any

KINDS: dict[str, str] = {
    "team": "team / club",
    "league": "league",
    "artist": "artist / band",
    "author": "author",
    "game": "game",
    "tech": "tech topic",
    "product": "product / brand",
    "place": "place / city",
    "show": "show / series",
    "stock": "stock / crypto",
    "hobby": "hobby",
    "person": "person (public figure)",
}
"""Kind key -> label. "person" means public figures only, never private people."""
DEFAULT_WATCH: dict[str, list[str]] = {
    "team": ["results", "matches", "table"],
    "league": ["table"],
    "artist": ["releases", "tours"],
    "author": ["releases"],
    "game": ["releases", "patches", "sales"],
    "tech": ["releases", "news"],
    "product": ["launches", "price"],
    "place": ["events"],
    "show": ["episodes", "seasons"],
    "stock": ["moves"],
    "hobby": ["events", "news"],
    "person": ["news", "works"],
}
STRENGTH = {1: "casual", 2: "fan", 3: "big fan"}
STATUSES = ("suggested", "active", "muted")
SCOPES = ("me", "us")
ORIGINS = ("said", "app", "imported", "spotify", "chat", "mail", "calendar")
MAX_NAME = 80


@dataclass
class Interest:
    id: int
    name: str
    kind: str = "hobby"
    strength: int = 2
    watch_for: list[str] = field(default_factory=list)
    scope: str = "me"
    origin: str = "said"
    status: str = "active"
    muted_until: str | None = None
    """ISO day; the interest is quiet until (and including) this day."""
    spoiler: bool = False
    """Hide results ("Result is in. Open to see.") for something you watch later."""
    source_ids: dict[str, Any] = field(default_factory=dict)
    """Stable keys per source, e.g. {"openligadb": {"team_id": 7, "team": "Example FC", "leagues": [...]}}."""
    created: float = 0.0
    last_signal: float = 0.0

    def effective_status(self, today: date) -> str:
        """`muted` turns back into `active` after `muted_until`."""
        if self.status == "muted" and self.muted_until and self.muted_until < today.isoformat():
            return "active"
        return self.status

    def live(self, today: date) -> bool:
        return self.effective_status(today) == "active"

    def as_dict(self, today: date | None = None) -> dict[str, Any]:
        return {
            "id": self.id, "name": self.name, "kind": self.kind,
            "kind_label": KINDS.get(self.kind, self.kind),
            "strength": self.strength, "strength_label": STRENGTH.get(self.strength, ""),
            "watch_for": list(self.watch_for), "scope": self.scope, "origin": self.origin,
            "status": self.effective_status(today) if today else self.status, "muted_until": self.muted_until,
            "spoiler": self.spoiler, "sources": sorted(self.source_ids), "created": self.created,
        }  # fmt: skip


@dataclass
class Event:
    """Something a source found for one interest. `key` = interest + type + external id (dedupe)."""

    interest_id: int
    type: str
    title: str
    ts: float
    """When it happens/happened (epoch seconds)."""
    ext_id: str
    source: str = ""
    url: str = ""
    payload: dict[str, Any] = field(default_factory=dict)

    @property
    def key(self) -> str:
        return f"{self.interest_id}|{self.type}|{self.ext_id}"


def clean_name(text: str) -> str:
    name = " ".join(str(text).split()).strip(" .,!?:;\"'“”„")
    return name[:MAX_NAME]


def norm(name: str) -> str:
    return clean_name(name).lower()


_KIND_HINT = re.compile(
    r"\s*(?:\((?P<p>[^)]+)\)|\bas (?:a |an )?(?P<a>[\w /]+)|\bals (?P<g>[\w /]+))\s*$", re.IGNORECASE
)
_HINT_WORDS = {
    "team": ("team", "club", "verein", "mannschaft"),
    "league": ("league", "liga"),
    "artist": ("band", "artist", "singer", "musician", "künstler", "sänger", "sängerin"),
    "author": ("author", "writer", "autor", "autorin"),
    "game": ("game", "spiel", "videogame"),
    "tech": ("tech", "topic", "language", "framework", "thema"),
    "product": ("product", "brand", "marke", "produkt"),
    "place": ("place", "city", "town", "stadt", "ort"),
    "show": ("show", "series", "serie", "tv show", "podcast"),
    "stock": ("stock", "crypto", "share", "aktie", "coin", "etf"),
    "hobby": ("hobby",),
    "person": ("person", "athlete", "driver", "scientist", "player", "spieler"),
}
_TEAM_RX = re.compile(
    r"\b(fc|sc|sv|vfb|vfl|tsg|bvb|afc|cf|ac|united|city|rovers|athletic|borussia|eintracht|"
    r"fortuna|hertha|werder|kickers|dynamo|union)\b",
    re.IGNORECASE,
)
_LEAGUE_RX = re.compile(r"\b(bundesliga|liga|league|serie a|nba|nfl|nhl|formula 1|f1)\b", re.IGNORECASE)
_STOCK_WORDS = {"bitcoin", "ethereum", "btc", "eth", "solana", "dogecoin", "msci world", "s&p 500", "dax"}
_TECH_WORDS = {
    "python", "rust", "kubernetes", "linux", "docker", "react", "kotlin", "android", "ai", "llm",
    "machine learning", "home assistant", "raspberry pi", "postgres", "typescript", "go", "golang",
}  # fmt: skip
_HOBBY_WORDS = {
    "cooking", "kochen", "hiking", "wandern", "running", "laufen", "cycling", "radfahren", "climbing",
    "bouldern", "photography", "fotografie", "gardening", "chess", "schach", "yoga", "baking", "backen",
    "fishing", "angeln", "knitting", "stricken", "football", "fußball", "fussball", "tennis", "skiing",
}  # fmt: skip
_SHOW_RX = re.compile(r"\b(season|staffel|the show|series|serie)\b", re.IGNORECASE)


def split_hint(text: str) -> tuple[str, str | None]:
    """'Example FC (team)' / 'X as a band' / 'X als Band' -> (name, kind) when the hint names a kind."""
    m = _KIND_HINT.search(text)
    if m:
        hint = (m.group("p") or m.group("a") or m.group("g") or "").strip().lower()
        for kind, words in _HINT_WORDS.items():
            if hint in words or hint == kind:
                return clean_name(text[: m.start()]), kind
    return clean_name(text), None


def guess_kind(name: str, known_teams: list[str] | None = None) -> str:
    """Local guess (no model, no network); the confirm card lets the user change it."""
    low = norm(name)
    if any(low == norm(t) for t in known_teams or []):
        return "team"
    if low in _STOCK_WORDS or re.fullmatch(r"\$?[A-Z]{2,5}", name.strip()):
        return "stock"
    if _TEAM_RX.search(name):
        return "team"
    if _LEAGUE_RX.search(name):
        return "league"
    if low in _TECH_WORDS:
        return "tech"
    if low in _HOBBY_WORDS or low.endswith("ing"):
        return "hobby"
    if _SHOW_RX.search(name):
        return "show"
    return "artist" if len(low.split()) <= 3 and name[:1].isupper() else "hobby"


def guess_strength(phrase: str) -> int:
    low = phrase.lower()
    if re.search(r"\b(big fan|huge fan|love|großer fan|riesen ?fan|liebe|obsessed)\b", low):
        return 3
    if re.search(r"\b(a bit|a little|casual|ein bisschen|etwas)\b", low):
        return 1
    return 2
