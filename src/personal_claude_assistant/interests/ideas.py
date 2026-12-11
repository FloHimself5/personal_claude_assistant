# ruff: noqa: E501
"""Idea wording from interests (date nights, gifts): plain EN/DE templates, optionally polished by one model call.

The model call only runs when the autonomy policy allows it (`model_blocked()` is empty: daily budget and the
5-hour window, i.e. the 90 % rule); otherwise, or on any failure, the template text is used as is."""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable

from ..core.autonomy_service import autonomy

log = logging.getLogger("assistant")

Oneshot = Callable[[str, str], Awaitable[str]]
"""(prompt, ref) -> answer text."""
MAX_IDEA = 140

DATE_TEMPLATES: dict[str, dict[str, str]] = {
    "en": {
        "team": "Watch a {name} match together",
        "league": "Watch a {name} match together",
        "show": "Series night: {name}",
        "artist": "Listening evening with {name}",
        "author": "Reading evening: {name}",
        "game": "Game night: {name}",
        "place": "A day out around {name}",
        "hobby": "Try {name} together",
        "default": "An evening around {name}",
    },
    "de": {
        "team": "Zusammen ein Spiel von {name} schauen",
        "league": "Zusammen ein Spiel der {name} schauen",
        "show": "Serienabend: {name}",
        "artist": "Hörabend mit {name}",
        "author": "Leseabend: {name}",
        "game": "Spieleabend: {name}",
        "place": "Ein Ausflug nach {name}",
        "hobby": "{name} zusammen ausprobieren",
        "default": "Ein Abend rund um {name}",
    },
}
GIFT_TEMPLATES: dict[str, dict[str, str]] = {
    "en": {
        "team": "Something from {name} (shirt, scarf, match tickets)",
        "league": "Match tickets for a {name} game",
        "show": "Something from {name} (merch, box set, book)",
        "artist": "A record or concert ticket for {name}",
        "author": "A new book by {name}",
        "game": "Something for {name} (expansion, accessory)",
        "place": "A trip or a voucher for {name}",
        "hobby": "Something for {name} (gear, a class)",
        "default": "Something around {name}",
    },
    "de": {
        "team": "Etwas von {name} (Trikot, Schal, Spielkarten)",
        "league": "Tickets für ein Spiel der {name}",
        "show": "Etwas zu {name} (Merch, Box-Set, Buch)",
        "artist": "Eine Platte oder ein Konzertticket für {name}",
        "author": "Ein neues Buch von {name}",
        "game": "Etwas für {name} (Erweiterung, Zubehör)",
        "place": "Eine Reise oder ein Gutschein für {name}",
        "hobby": "Etwas für {name} (Ausrüstung, ein Kurs)",
        "default": "Etwas rund um {name}",
    },
}


def _pick(table: dict[str, dict[str, str]], lang: str, kind: str, name: str) -> str:
    t = table.get(lang) or table["en"]
    return (t.get(kind) or t["default"]).format(name=name)


def date_idea(name: str, kind: str, lang: str = "en") -> str:
    return _pick(DATE_TEMPLATES, lang, kind, name)


def gift_idea(name: str, kind: str, lang: str = "en") -> str:
    return _pick(GIFT_TEMPLATES, lang, kind, name)


async def polish(oneshot: Oneshot | None, purpose: str, name: str, fallback: str, lang: str, ref: str) -> str:
    """The model's one-line wording of `fallback`, or `fallback` itself when the model must not or cannot run."""
    auto = autonomy()
    if oneshot is None or auto is None:
        return fallback
    try:
        if auto.policy.model_blocked():
            return fallback
        language = "German" if lang == "de" else "English"
        prompt = (
            f"Rewrite this {purpose} idea as one short, warm, concrete line in {language} (max 120 characters, "
            f"no quotes, no extra text). Topic: {name}. Idea: {fallback}"
        )
        out = " ".join((await oneshot(prompt, ref) or "").split()).strip("\"' ")
    except Exception as e:  # noqa: BLE001 - no model now: the template does it
        log.info("ideas: model wording failed (%s)", type(e).__name__)
        return fallback
    return out if 3 <= len(out) <= MAX_IDEA else fallback
