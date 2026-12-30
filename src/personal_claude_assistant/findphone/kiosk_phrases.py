"""What counts as "find Alex's phone" at the shared display, without a model call. The whole message must be
the phrase, and the name must be one of the household; everything else goes to the model."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Sequence
from typing import NamedTuple

MAX_LEN = 80

_CALL = re.compile(r"^(?:(?:hey|hei|hi|hallo|hello|ok|okay) )?jarvis ")
_PHONE = r"(?:(?:cell|mobile|smart) ?phone|phone|mobile|handy|telefon|mobiltelefon)"
_OF = re.compile(rf"\b(?:(?:the|das|a) )?({_PHONE}) (?:of|from|von) (\w+)")
# "the phone of Sam", "das Handy von Sam" -> "sam handy"
_EDGE_EN = r"(?: please| loud| loudly| now)*"
_EDGE_DE = r"(?: bitte| mal| laut| jetzt)*"

_ENGLISH = [
    re.compile(p + _EDGE_EN)
    for p in (
        r"(?:please )?(?:(?:can|could) (?:you|we) )?(?:please )?(?:help me )?"
        rf"(?:find|ring|call|search|look for|search for) (?P<who>.+?) {_PHONE}",
        rf"(?:please )?(?:make|let) (?P<who>.+?) {_PHONE} ring",
        rf"(?:where is|where s|wheres) (?P<who>.+?) {_PHONE}",
        rf"i (?:can t|cannot|cant|can not) find (?P<who>.+?) {_PHONE}",
        rf"i (?:have |ve )?(?:lost|misplaced) (?P<who>.+?) {_PHONE}",
    )
]
_GERMAN = [
    re.compile(p + _EDGE_DE)
    for p in (
        rf"(?:bitte )?(?:finde|suche?|klingel|klingle)(?: bitte| mal)* (?P<who>.+?) {_PHONE}",
        rf"(?:bitte )?ruf(?: bitte| mal)* (?P<who>.+?) {_PHONE} an",
        rf"(?:bitte )?lasse?(?: bitte| mal)* (?P<who>.+?) {_PHONE}(?: bitte| mal| laut)* (?:klingeln|lauten)",
        rf"(?:kannst|konntest) du (?:bitte |mal )*(?P<who>.+?) {_PHONE}(?: bitte| mal| laut)* "
        r"(?:finden|suchen|klingeln lassen|klingeln|anrufen)",
        rf"wo (?:ist|liegt)(?: denn| nur)* (?P<who>.+?) {_PHONE}",
        rf"ich (?:finde|suche) (?P<who>.+?) {_PHONE}(?: nicht mehr| nicht)?",
    )
]
_GERMAN_WORD = re.compile(r"\b(?:handy|telefon|mobiltelefon)\b")
_WHOSE = {"my", "the", "a", "our", "mein", "das", "ein", "unser"}
"""The display cannot know who is speaking: it asks."""

_STOP_EN = re.compile(
    rf"(?:please )?stop(?: it| (?:(?:the|that) )?(?:ringing|{_PHONE})(?: ringing)?)?{_EDGE_EN}"
    r"|(?:i |we )?(?:have |ve )?(?:found it|got it)(?: thanks| thank you)?"
)
_STOP_DE = re.compile(
    r"(?:bitte )?(?:stopp|stoppe|stoppen|aufhoren|hor auf(?: zu klingeln)?)"
    rf"(?: (?:das )?(?:klingeln|{_PHONE}))?{_EDGE_DE}"
    r"|(?:(?:ich |wir )?(?:hab|habe|haben)(?: es| s)? )?gefunden(?: danke)?"
)


class Wish(NamedTuple):
    what: str
    """ring | choose (whose phone?) | stop"""
    who: str | None = None
    """Instance name (ring), None otherwise."""
    lang: str | None = None
    """The language of the words, None when they are the same in both."""


def normal(text: str) -> str:
    """Lower case, no accents or punctuation, no "Hey Jarvis" in front."""
    t = unicodedata.normalize("NFKD", text.casefold())
    t = "".join(c for c in t if not unicodedata.combining(c))
    return _CALL.sub("", " ".join(re.sub(r"[\W_]+", " ", t).split()) + " ").strip()


def _matches(said: str, people: Sequence[tuple[str, str]]) -> list[str]:
    """Instances of the people `said` can mean: "sam", "sams" and "sam s" are Sam."""
    out = []
    for instance, name in people:
        full = normal(name)
        forms = {full, full.split(" ")[0]} - {""}
        if any(said in (n, f"{n}s", f"{n} s") for n in forms):
            out.append(instance)
    return out


def wish(
    text: str, people: Sequence[tuple[str, str]], *, active: bool = False, asked: bool = False
) -> Wish | None:
    """`people` = (instance, name). `active`: a phone is being rung, so "stop" means that. `asked`: the
    display has just asked whose phone, so a name alone is the answer. None: about something else."""
    if len(text) > MAX_LEN:
        return None
    t = normal(text)
    if active and _STOP_EN.fullmatch(t):
        return Wish("stop", None, None if t == "stop" else "en")
    if active and _STOP_DE.fullmatch(t):
        return Wish("stop", None, "de")
    if asked and len(hits := _matches(re.sub(r" (?:please|bitte)$", "", t), people)) == 1:
        return Wish("ring", hits[0])
    t = _OF.sub(r"\2 \1", t)
    for lang, patterns in (("de", _GERMAN), ("en", _ENGLISH)):
        for p in patterns:
            if not (m := p.fullmatch(t)):
                continue
            if _GERMAN_WORD.search(t):  # "find Sams Handy"
                lang = "de"
            hits = _matches(m["who"], people)
            if len(hits) == 1:
                return Wish("ring", hits[0], lang)
            if hits or m["who"] in _WHOSE:
                return Wish("choose", None, lang)
    return None
