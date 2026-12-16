"""Speech-to-text helpers: language hint validation and fixing the assistant's misheard name."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

GREETINGS = ("hey", "hi", "hello", "okay", "ok", "hallo", "moin", "he", "ey")

DEFAULT_HOTWORDS = ["Jarvis"]
DEFAULT_CORRECTIONS = {
    "Java": "Jarvis",
    "Dschavis": "Jarvis",
    "Gervais": "Jarvis",
    "Travis": "Jarvis",
    "Jarvas": "Jarvis",
    "Charvis": "Jarvis",
    "Dscharvis": "Jarvis",
}


def clean_lang(lang: object) -> str | None:
    """A two-letter lowercase language code, else None (= auto-detect)."""
    return lang if isinstance(lang, str) and re.fullmatch(r"[a-z]{2}", lang) else None


def apply_corrections(text: str, table: dict[str, str]) -> str:
    """Replace a misheard name only at the start of the utterance or right after a greeting word
    (whole word, case-insensitive), so "I am learning Java" is never touched."""
    lower = {k.lower(): v for k, v in table.items() if k}
    if not lower or not text:
        return text
    words = "|".join(re.escape(k) for k in sorted(lower, key=len, reverse=True))
    greet = "|".join(GREETINGS)
    pattern = re.compile(
        rf"^(?P<pre>\s*(?:(?:{greet})\b[\s,.!:;-]*)?)(?P<w>{words})(?![\w'-])", re.IGNORECASE
    )
    return pattern.sub(lambda m: m.group("pre") + lower[m.group("w").lower()], text, count=1)


@dataclass
class SttTuning:
    """Recognition settings shared by the transcribers (from ``MediaConfig.stt_*``)."""

    hotwords: list[str] = field(default_factory=lambda: list(DEFAULT_HOTWORDS))
    prompt: str = ""
    vad: bool = True
    beam_size: int = 5
    corrections: dict[str, str] = field(default_factory=lambda: dict(DEFAULT_CORRECTIONS))

    @classmethod
    def from_config(cls, cfg) -> SttTuning:
        return cls(cfg.stt_hotwords, cfg.stt_prompt, cfg.stt_vad, cfg.stt_beam_size, cfg.stt_corrections)

    def prompt_text(self) -> str | None:
        """Hotwords plus extra vocabulary as one initial prompt (for backends without hotwords)."""
        return " ".join([*self.hotwords, self.prompt]).strip() or None
