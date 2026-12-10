"""Tiny French detector for user messages (stop words and accents, no model)."""

from __future__ import annotations

import re

from ..tts.text import DE_WORDS, EN_WORDS, FR_WORDS, fr_score

_WORD = re.compile(r"[a-zäöüßàâçéèêëîïôûùœ]+")
MIN_WORDS = 3


def is_french(text: str) -> bool:
    """True when the text has at least 3 words and reads more French than German or English."""
    low = text.lower()
    words = _WORD.findall(low)
    if len(words) < MIN_WORDS:
        return False
    fr = fr_score(low)
    de = sum(w in DE_WORDS for w in words) + 2 * len(re.findall(r"[äöüß]", low))
    en = sum(w in EN_WORDS for w in words)
    return fr >= 2 and fr > max(de, en) and sum(w in FR_WORDS for w in words) >= 1
