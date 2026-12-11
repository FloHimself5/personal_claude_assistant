"""Chat capture without a model: "I like X", "ich mag X", "follow X", "I'm a fan of X", "forget X as
interest".

Only a whole, short message matches (no question, no second clause), so "I like that, can you ..." still goes
to the agent. A match always ends in one confirm card; nothing is saved without a tap."""

from __future__ import annotations

import re
from dataclasses import dataclass

from .model import guess_strength, split_hint

_ADD = re.compile(
    r"^(?:i\s+(?:really\s+|also\s+)?(?:like|love|follow)|i'?m\s+(?:a\s+)?(?:big\s+|huge\s+)?fan\s+of|"
    r"i\s+am\s+(?:a\s+)?(?:big\s+|huge\s+)?fan\s+of|(?:please\s+)?follow|"
    r"ich\s+(?:mag|liebe|folge)|ich\s+bin\s+(?:ein\s+)?(?:großer\s+|riesen\s*)?fan\s+von|folge)\s+(?P<x>.+)$",
    re.IGNORECASE,
)
_FORGET = re.compile(
    r"^(?:forget\s+(?P<a>.+?)\s+as\s+(?:an?\s+)?interest|(?:stop\s+following|unfollow)\s+(?P<b>.+)|"
    r"vergiss\s+(?P<c>.+?)\s+als\s+interesse|(?:entfolge|nicht\s+mehr\s+folgen:?)\s+(?P<d>.+))$",
    re.IGNORECASE,
)
_SKIP_START = re.compile(
    r"^(it|that|this|these|those|you|your|him|her|them|me|us|to|up|on|the idea|the way|how|what|when|"
    r"es|das|dich|dir|euch|ihn|sie|zu|wie|was|wenn)\b",
    re.IGNORECASE,
)
MAX_WORDS = 6


@dataclass
class Capture:
    action: str  # "add" | "forget"
    name: str
    kind: str | None = None
    strength: int = 2


def parse(text: str) -> Capture | None:
    t = " ".join((text or "").split()).strip().rstrip(".!")
    if not t or "?" in t or "\n" in (text or "").strip():
        return None
    if m := _FORGET.match(t):
        name = next(g for g in m.groups() if g)
        return Capture("forget", name.strip(" \"'“”„")) if _ok(name) else None
    if m := _ADD.match(t):
        rest = m.group("x")
        if "," in rest or ";" in rest or _SKIP_START.match(rest):
            return None
        name, kind = split_hint(rest)
        name = re.sub(r"\s+(a lot|very much|so much|sehr|total)$", "", name, flags=re.IGNORECASE)
        if not _ok(name):
            return None
        return Capture("add", name, kind, guess_strength(t))
    return None


def _ok(name: str) -> bool:
    words = name.split()
    return 0 < len(words) <= MAX_WORDS and len(name) <= 80
