"""Set phrases in English and German -> sets (pure, no I/O).

"bench 3x8 @ 60kg", "Bankdrücken 3×8 mit 60", "3 Sätze à 8 mit 60 Kilo", "60 kg x 8", "pull-ups 3x10",
"10 Klimmzüge", "plank 3x60s", "rower 2000 m", "bench +2.5" (last time's sets, 2.5 kg heavier),
"squat +1 rep", "warm-up bench 5x40", "... rpe 8", "135 lb". Weights come back in kg (lb converted).

`parse` returns None when a number is left over that it cannot place, or when two readings clash: the
fast path then hands the message to Claude unchanged. The exercise text is whatever words remain after
the numbers and filler words are taken out; the caller matches it against the exercise aliases."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

LB = 0.45359237
MAX_SETS = 12
MAX_REPS = 100
MAX_KG = 500.0

_W_UNIT = r"(kg|kgs|kilo|kilos|kilogramm|kilogram|kilograms|lbs?|pounds?|pfund)"
_T_UNIT = r"(s|sec|secs|seconds?|sek|sekunden?|min|mins|minutes?|minuten?)"
_D_UNIT = r"(km|m|meter|metres?|meters)"
_REPS = r"(?:reps?|wdh\.?|wiederholungen|wiederholung|mal)"
_SETS = r"(?:sets?|s[aä]tze|satz|saetze|runden|rounds?)"
_NUM = r"(\d+(?:\.\d+)?)"
_AT = r"(?:@|\bat\b|\bmit\b|\bwith\b|\bbei\b|\bà\b|\bje\b)"

FILLERS = frozenset(
    "i did done log logged just have has ich habe hab hatte gemacht geschafft trainiert noch "
    "and und then dann sets set of a à an je zu with mit at bei reps rep wdh times mal x the der die das "
    "for fuer für on auf heute today now jetzt please bitte".split()
)
_WARMUP = re.compile(r"\b(?:warm[\s-]?ups?|warmup|aufw[aä]rm\w*|aufwaerm\w*)\b", re.I)


@dataclass
class SetIn:
    weight_kg: float | None = None
    reps: int | None = None
    seconds: int | None = None
    metres: float | None = None
    rpe: float | None = None
    warmup: bool = False


@dataclass
class Parsed:
    exercise: str
    """Remaining words (the exercise as typed, possibly empty)."""
    sets: list[SetIn] = field(default_factory=list)
    plus_kg: float | None = None
    """"+2.5": last time's weight plus this (kg); with sets given and no weight ("pull-ups 3x8 +10 kg")
    the caller decides: added weight on a bodyweight lift, else last time's weight plus this."""
    plus_reps: int | None = None
    """"+1 rep": last time's sets with this many more reps."""

    @property
    def relative(self) -> bool:
        return not self.sets and (self.plus_kg is not None or self.plus_reps is not None)


def to_kg(value: float, unit: str) -> float:
    u = unit.lower()
    if u.startswith(("lb", "pound", "pfund")):
        return float(round(value * LB, 2))
    return float(round(value, 2))


def _seconds(value: float, unit: str) -> int:
    return int(round(value * 60)) if unit.lower().startswith("min") else int(round(value))


def _metres(value: float, unit: str) -> float:
    return value * 1000 if unit.lower() == "km" else value


def _prep(text: str) -> str:
    t = text.strip().casefold().replace("×", "x").replace("*", "x")
    t = re.sub(r"(\d),(\d)", r"\1.\2", t)  # 2,5 -> 2.5
    t = re.sub(r"(\d)\s*x\s*(\d)", r"\1 x \2", t)
    t = re.sub(r"(\d)(?=[a-zäöüß@+])", r"\1 ", t)  # 60kg -> 60 kg, 3x8 stays (x handled above)
    t = re.sub(r"(?<=[a-zäöüß@])(?=\d)", " ", t)  # @60 -> @ 60
    return re.sub(r"[!?;:]+$|[.](?=\s|$)", " ", t)


class _Cut:
    """The text with matched spans blanked out (so later patterns cannot reuse them)."""

    def __init__(self, text: str) -> None:
        self.text = text

    def take(self, rx: str) -> list[re.Match[str]]:
        found = list(re.finditer(rx, self.text, re.I))
        for m in reversed(found):
            self.text = self.text[: m.start()] + " " * (m.end() - m.start()) + self.text[m.end() :]
        return found


def parse(text: str, unit: str = "kg") -> Parsed | None:
    """`unit`: what a bare weight ("mit 60") means ("kg" or "lb")."""
    c = _Cut(_prep(text))
    warmup = bool(c.take(_WARMUP.pattern))
    rpe = None
    if m := c.take(rf"(?:@\s*)?\brpe\s*{_NUM}"):
        rpe = float(m[0][1])
        if not 1 <= rpe <= 10:
            return None
    plus_kg = plus_reps = None
    if m := c.take(rf"\+\s*(\d+)\s*{_REPS}"):
        plus_reps = int(m[0][1])
    if m := c.take(rf"\+\s*{_NUM}\s*{_W_UNIT}?(?![\d.])"):
        plus_kg = to_kg(float(m[0][1]), m[0][2] or unit)

    n_sets: int | None = None
    reps: int | None = None
    weight: float | None = None
    seconds: int | None = None
    metres: float | None = None

    # "60 kg x 8 (x 3)": weight x reps (x sets)
    if m := c.take(rf"{_NUM}\s*{_W_UNIT}\s*x\s*(\d+)(?:\s*x\s*(\d+))?"):
        if len(m) > 1:
            return None
        weight, reps = to_kg(float(m[0][1]), m[0][2]), int(m[0][3])
        n_sets = int(m[0][4]) if m[0][4] else None
    # "3 x 8", "3 x 60 s", "3 x 500 m"
    if m := c.take(rf"\b(\d+)\s*x\s*{_NUM}\s*(?:{_T_UNIT}|{_D_UNIT})?(?![\w.])(?!\s*{_W_UNIT}\b)"):
        if len(m) > 1 or n_sets is not None:
            return None
        a, b = int(m[0][1]), float(m[0][2])
        if m[0][3]:
            n_sets, seconds = a, _seconds(b, m[0][3])
        elif m[0][4]:
            n_sets, metres = a, _metres(b, m[0][4])
        elif a > MAX_SETS and b == int(b):  # "100 x 5": weight x reps
            weight, reps = to_kg(a, unit), int(b)
        elif b == int(b):
            n_sets, reps = a, int(b)
        else:
            return None
    # "3 Sätze à 8", "3 sets of 8 reps", "3 Sätze mit je 8 Wiederholungen"
    if m := c.take(rf"\b(\d+)\s*{_SETS}\s*(?:of|à|a|zu|mit je|je|mit|x|with)?\s*(\d+)(?:\s*{_REPS})?\b"):
        if len(m) > 1 or n_sets is not None:
            return None
        n_sets, reps = int(m[0][1]), int(m[0][2])
    if m := c.take(rf"\b(\d+)\s*{_SETS}\b"):
        if len(m) > 1 or n_sets is not None:
            return None
        n_sets = int(m[0][1])
    if m := c.take(rf"\b(\d+)\s*{_REPS}(?!\w)"):
        if len(m) > 1 or reps is not None:
            return None
        reps = int(m[0][1])
    # weights: "60 kg", "@ 60", "mit 60"
    if m := c.take(rf"(?:{_AT}\s*)?{_NUM}\s*{_W_UNIT}(?!\w)"):
        if len(m) > 1 or weight is not None:
            return None
        weight = to_kg(float(m[0][1]), m[0][2])
    if m := c.take(rf"{_AT}\s*{_NUM}(?![\w.])"):
        if len(m) > 1 or weight is not None:
            return None
        weight = to_kg(float(m[0][1]), unit)
    if m := c.take(rf"\b{_NUM}\s*{_T_UNIT}(?!\w)"):
        if len(m) > 1 or seconds is not None:
            return None
        seconds = _seconds(float(m[0][1]), m[0][2])
    if m := c.take(rf"\b{_NUM}\s*{_D_UNIT}(?!\w)"):
        if len(m) > 1 or metres is not None:
            return None
        metres = _metres(float(m[0][1]), m[0][2])
    if re.search(r"\d\s*x\b|\bx\s*\d", c.text):
        return None  # "3 x 60 kg": sets or weight?
    # "10 Klimmzüge": a lone count is reps
    if reps is None and seconds is None and metres is None and (m := c.take(r"(?<![\w.])(\d+)(?![\w.])")):
        if len(m) > 1:
            return None
        reps = int(m[0][1])
    if re.search(r"\d", c.text):
        return None  # a number we could not place

    words = [w for w in re.split(r"[\s,]+", c.text.replace("+", " ")) if w]
    while words and words[0] in FILLERS:
        words.pop(0)
    while words and words[-1] in FILLERS:
        words.pop()
    exercise = " ".join(words)

    has_spec = any(v is not None for v in (reps, seconds, metres, weight, n_sets))
    if not has_spec:
        if plus_kg is None and plus_reps is None:
            return None
        return Parsed(exercise, [], plus_kg, plus_reps)
    if reps is None and seconds is None and metres is None:
        return None  # "3 sets" or "mit 60 kg" alone: not a set
    n = n_sets or 1
    if not 1 <= n <= MAX_SETS or (reps is not None and not 1 <= reps <= MAX_REPS):
        return None
    if weight is not None and not 0 < weight <= MAX_KG:
        return None
    if plus_kg is not None and weight is not None:
        return None  # "3x8 @ 60 +2.5": two weights
    one = SetIn(weight, reps, seconds, metres, rpe, warmup)
    return Parsed(exercise, [SetIn(**vars(one)) for _ in range(n)], plus_kg, plus_reps)
