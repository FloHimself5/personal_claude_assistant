"""Facts stay local (B60): the model sees kinds and placeholders, never titles, names or mail bodies.

Flow: collectors produce typed facts -> `FactSheet.add` swaps each for a placeholder (`{T1}` time,
`{A1}` amount, `{E1}` event, `{H1}` headline, `{P1}` place, `{M1}` person/mail, `{X1}` other) ->
the model writes connective text around the placeholders -> `reinsert` puts the verbatim values
back -> `validate` checks every number in the result exists in the facts. Any failure = template."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import Protocol

log = logging.getLogger(__name__)

PREFIX = {"time": "T", "amount": "A", "event": "E", "headline": "H", "place": "P", "person": "M"}
SHOWN = ("time", "amount")
"""Kinds whose value the model may see (a time or an amount is no identifying text)."""
_PLACEHOLDER = re.compile(r"\{([A-Z]\d+)\}")
_NUMBER = re.compile(r"\d+(?:[.,:]\d+)*")


@dataclass
class Fact:
    placeholder: str
    kind: str
    value: str
    """Verbatim text; never sent to the model unless `kind` is in SHOWN."""
    label: str = ""
    """What the model may know instead (e.g. ``appointment(medical)``)."""


@dataclass
class FactSheet:
    facts: dict[str, Fact] = field(default_factory=dict)
    _count: dict[str, int] = field(default_factory=dict)

    def add(self, kind: str, value: str, label: str = "") -> str:
        """Placeholder for `value` (the same value of the same kind keeps its placeholder)."""
        for f in self.facts.values():
            if f.kind == kind and f.value == value:
                return "{" + f.placeholder + "}"
        letter = PREFIX.get(kind, "X")
        n = self._count[letter] = self._count.get(letter, 0) + 1
        ph = f"{letter}{n}"
        self.facts[ph] = Fact(ph, kind, value, label or kind)
        return "{" + ph + "}"

    def prompt_view(self) -> str:
        """What the model gets: ``{T1}=09:00, {E1}=appointment(medical)`` (hidden kinds: the label)."""
        return ", ".join(
            f"{{{f.placeholder}}}={f.value if f.kind in SHOWN else f.label}" for f in self.facts.values()
        )

    def reinsert(self, text: str) -> str | None:
        """Placeholders -> verbatim values; None when the text uses a placeholder that does not exist."""
        bad = False

        def sub(m: re.Match[str]) -> str:
            nonlocal bad
            f = self.facts.get(m.group(1))
            if f is None:
                bad = True
                return ""
            return f.value

        out = _PLACEHOLDER.sub(sub, text)
        return None if bad else out

    def numbers(self) -> set[str]:
        return {n for f in self.facts.values() for n in _NUMBER.findall(f.value)}

    def validate(self, text: str) -> bool:
        """Every number (time, amount, count) of the finished text exists in the facts; no stray braces."""
        if "{" in text or "}" in text:
            return False
        return all(n in self.numbers() for n in _NUMBER.findall(text))


class OneShot(Protocol):
    async def oneshot(
        self, prompt: str, *, source: str, ref: str, model: str | None = None
    ) -> str | None: ...


PHRASE_PROMPT = (
    "You phrase one line of a morning briefing. Rewrite the DRAFT warmly and briefly (max {words} words, "
    "one sentence, no emoji, no markdown). Keep every {{placeholder}} exactly as written and use each at "
    "most once; they stand for text you must not know. Do not add numbers, names or times of your own; "
    "do not invent facts.\nPlaceholders: {view}\nDRAFT: {draft}"
)


async def phrase(
    draft: str,
    sheet: FactSheet,
    agent: OneShot | None,
    model: str | None,
    ref: str,
    words: int = 25,
) -> str:
    """`draft` (with placeholders) as finished text: model-phrased and validated, else the draft itself
    with the values re-inserted. `agent` None = template-only mode."""
    fallback = sheet.reinsert(draft)
    if fallback is None:  # a bug in the caller: never ship placeholders
        return re.sub(_PLACEHOLDER, "", draft).strip()
    if agent is None:
        return fallback
    prompt = PHRASE_PROMPT.format(words=words, view=sheet.prompt_view(), draft=draft)
    try:
        raw = await agent.oneshot(prompt, source="routine", ref=ref, model=model)
    except Exception:
        log.exception("brief phrasing failed; using the template")
        return fallback
    text = (raw or "").strip().splitlines()[0].strip() if raw and raw.strip() else ""
    done = sheet.reinsert(text) if text else None
    if done is None or not sheet.validate(done) or len(done.split()) > words * 2:
        log.info("brief phrasing rejected by the validator; using the template")
        return fallback
    return done
