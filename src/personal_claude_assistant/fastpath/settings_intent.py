# ruff: noqa: E501
"""Fast-path intent "settings": "Sprachausgabe aus", "turn off voice replies", "dark mode on", "enable the
journal prompt".

Only an on/off phrase whose name is exactly one setting of the catalog (usersettings/catalog.py: key, label
or one of its words) runs locally; a ``change`` setting is changed with the Undo card, an ``ask`` one gets
its Yes/No card, a refer-only one goes to Claude (which points to the place). Anything longer, a question
or a second clause goes to Claude unchanged."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .service import FastPath, Plan

MAX_LEN = 60
_ON = {"on", "an", "ein", "einschalten", "anschalten", "aktivieren", "enable", "aktiv"}
_OFF = {"off", "aus", "ausschalten", "abschalten", "deaktivieren", "disable"}
_V = r"on|off|an|aus|ein|einschalten|anschalten|ausschalten|abschalten|aktivieren|deaktivieren"
_PATTERNS = [
    re.compile(rf"^(?:please\s+|bitte\s+)?(?:turn|switch|schalte?|mach(?:e)?|stell(?:e)?)?\s*(?P<name>.+?)\s+(?P<v>{_V})$", re.I),
    re.compile(r"^(?:please\s+)?(?:turn|switch)\s+(?P<v>on|off)\s+(?P<name>.+)$", re.I),
    re.compile(r"^(?:please\s+)?(?P<v>enable|disable)\s+(?P<name>.+)$", re.I),
]  # fmt: skip
_ARTICLES = re.compile(r"^(?:the|my|die|den|das|der|meine|mein)\s+", re.I)
_DARK = re.compile(r"dark|dunkel", re.I)


def match(text: str) -> tuple[str, bool] | None:
    """(setting name, on) for a plain on/off phrase, else None."""
    t = " ".join(text.strip().rstrip(".!").split())
    if not t or len(t) > MAX_LEN or "?" in t or "\n" in text:
        return None
    for rx in _PATTERNS:
        if (m := rx.match(t)) is not None:
            v = m["v"].lower()
            on = True if v in _ON or v == "enable" else False if v in _OFF or v == "disable" else None
            if on is None:
                return None
            name = _ARTICLES.sub("", m["name"].strip())
            return (name, on) if name else None
    return None


def value_for(key: str, name: str, on: bool) -> object | None:
    """The value an on/off phrase means for setting `key` (None: no plain on/off reading)."""
    from ..usersettings import catalog

    s = catalog.get(key)
    if s is None:
        return None
    if s.kind == "bool":
        return on
    if key == "voice.replies":
        return "voice" if on else "off"  # "on" again = the default: speak when spoken to
    if key == "theme.mode":
        dark = bool(_DARK.search(name))
        return ("dark" if on else "light") if dark else ("light" if on else "dark")
    return None


def plan(fp: FastPath, text: str, channel: str, chat_id: str) -> Plan | None:
    from ..usersettings import catalog
    from ..usersettings.reply import failure_text, is_app, post_ask, post_change
    from .service import MARK, Plan, guess_lang

    svc = fp.settings
    if svc is None or (got := match(text)) is None:
        return None
    name, on = got
    scored = catalog.find_scored(name)
    if not scored or scored[0][0] < 100 or (len(scored) > 1 and scored[1][0] >= 100):
        return None  # not exactly one setting by that name
    s = scored[0][1]
    tier = svc.effective_tier(s)
    if tier == "refer" or not svc.available(s):
        return None
    value = value_for(s.key, name, on)
    if value is None:
        return None
    lang = "de" if guess_lang(text) == "de" or re.search(r"\b(?:aus|an|ein)\b", text, re.I) else "en"
    ch = fp.channels.get(channel)
    chat_key = f"{channel}:{chat_id}"

    async def run() -> str:
        if tier == "ask":
            out = await post_ask(ch, chat_id, s, value, lang, chat_key)
        else:
            change = await svc.set(s, value, chat_key, actor="fastpath")
            if not change.ok:
                return f"{MARK} {failure_text(change, lang, svc, is_app(ch))}"
            out = await post_change(svc, ch, chat_id, change, lang, chat_key)
        if ch is not None and getattr(ch, "send_actions", None) is not None:
            return ""  # the card is the answer
        return f"{MARK} {out}"

    return Plan("settings", lang, ("settings", s.key, str(value)), run)
