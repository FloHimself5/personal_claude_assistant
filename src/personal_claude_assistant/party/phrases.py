"""What counts as "party party" and "party stop". The whole message must be the phrase: "party party
decorations for the shopping list" is not one."""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Literal

Wish = Literal["start", "stop"]

MAX_LEN = 80
_CALL = re.compile(r"^(?:(?:hey|hei|hi|hallo|hello|ok|okay) )?jarvis ")
_HEARD = r"(?:party|partys|parties|parti|partie|partei|parteien|pardy)"
"""How speech recognition writes "party", the German one above all."""
_ONE = re.compile(rf"\b{_HEARD}\b")
_MANY = re.compile(rf"\b{_HEARD}(?: ?{_HEARD}){{1,3}}\b")
_STOP = re.compile(
    r"party (?:party )?(?:stop|stopp|stoppen|off|over|aus|ende|beenden|schluss)"
    r"|(?:stop|stopp|stoppe|end|beende) (?:the |this |die )?party(?: party)?"
)
_GERMAN = re.compile(r"\b(?:partei|parteien|stopp|stoppen|stoppe|aus|ende|beenden|beende|schluss|die)\b")


def _words(text: str) -> str:
    t = " ".join(re.sub(r"[\W_]+", " ", text.casefold()).split())
    return _CALL.sub("", t + " ").strip()


def normal(text: str) -> str:
    """Lower case, no punctuation, no "Hey Jarvis" in front, one spelling of party, at most two of them."""
    return _ONE.sub("party", _MANY.sub("party party", _words(text)))


class Phrases:
    def __init__(self, start: Iterable[str]) -> None:
        self.start = {normal(p) for p in start} - {""}

    def wish(self, text: str) -> tuple[Wish, str | None] | None:
        """(start | stop, "de" if the words are German); None: the message is about something else."""
        if len(text) > MAX_LEN:
            return None
        t = normal(text)
        lang = "de" if _GERMAN.search(_words(text)) else None
        if _STOP.fullmatch(t):
            return "stop", lang
        return ("start", lang) if t in self.start else None
