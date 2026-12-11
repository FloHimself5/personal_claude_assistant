"""The curated question pool (``questions.txt``: ``tag|English|Deutsch``, one per line, append-only so the
ids ``q001``... stay stable). Local only: no model call, no network."""

from __future__ import annotations

import random
from dataclasses import dataclass
from datetime import date, timedelta
from functools import lru_cache
from pathlib import Path

TAGS = ("light", "deep", "fun", "future")
DATA = Path(__file__).with_name("questions.txt")
NO_REPEAT_DAYS = 365


@dataclass(frozen=True)
class Question:
    id: str
    tag: str
    en: str
    de: str

    def text(self, lang: str) -> str:
        return self.de if lang == "de" else self.en


@lru_cache(maxsize=1)
def load(path: Path = DATA) -> tuple[Question, ...]:
    out: list[Question] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        tag, en, de = (p.strip() for p in line.split("|", 2))
        out.append(Question(f"q{len(out) + 1:03d}", tag, en, de))
    return tuple(out)


def get(qid: str) -> Question | None:
    return next((q for q in load() if q.id == qid), None)


def pick(day: date, asked_recently: set[str]) -> Question | None:
    """The question for `day`: not asked within the last year, tags rotate (light, deep, fun, future).
    Deterministic per day, so both Jarvis would choose the same one. None when the pool is used up."""
    rng = random.Random(day.isoformat())
    free = [q for q in load() if q.id not in asked_recently]
    if not free:
        return None
    tag = TAGS[day.toordinal() % len(TAGS)]
    preferred = [q for q in free if q.tag == tag] or free
    return rng.choice(preferred)


def since(day: date) -> str:
    return (day - timedelta(days=NO_REPEAT_DAYS)).isoformat()
