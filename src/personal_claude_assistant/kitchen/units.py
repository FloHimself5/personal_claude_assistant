"""Units and names: normalise quantities to a base unit (g, ml, pcs), match product names.

Mass and volume convert within themselves (EL = 15 ml, TL = 5 ml count as volume); any other unit is its own
dimension and only compares with itself. The base unit is only for calculating (stock, coverage): recipes also
keep the amount as written (``as_written``), and that is what people see.
"""

from __future__ import annotations

import re

# alias -> (base unit, factor to base)
UNITS: dict[str, tuple[str, float]] = {
    "g": ("g", 1),
    "gr": ("g", 1),
    "gramm": ("g", 1),
    "kg": ("g", 1000),
    "mg": ("g", 0.001),
    "ml": ("ml", 1),
    "cl": ("ml", 10),
    "dl": ("ml", 100),
    "l": ("ml", 1000),
    "liter": ("ml", 1000),
    "el": ("ml", 15),
    "tl": ("ml", 5),
    "tbsp": ("ml", 15),
    "tsp": ("ml", 5),
    "pcs": ("pcs", 1),
    "pc": ("pcs", 1),
    "stk": ("pcs", 1),
    "stück": ("pcs", 1),
    "stueck": ("pcs", 1),
    "x": ("pcs", 1),
    "": ("pcs", 1),
    "tasse": ("ml", 250),
    "tassen": ("ml", 250),
    "cup": ("ml", 240),
    "cups": ("ml", 240),
    "tablespoon": ("ml", 15),
    "tablespoons": ("ml", 15),
    "tbsps": ("ml", 15),
    "esslöffel": ("ml", 15),
    "teaspoon": ("ml", 5),
    "teaspoons": ("ml", 5),
    "tsps": ("ml", 5),
    "teelöffel": ("ml", 5),
    "litre": ("ml", 1000),
    "kilo": ("g", 1000),
    "oz": ("g", 28.35),
    "lb": ("g", 453.6),
    "lbs": ("g", 453.6),
    "pinch": ("prise", 1),
    "prisen": ("prise", 1),
    "stücke": ("pcs", 1),
    "stuecke": ("pcs", 1),
    "pieces": ("pcs", 1),
    "piece": ("pcs", 1),
}
DISPLAY = {"pcs": "Stk"}


def norm_unit(unit: str | None) -> str:
    """Base unit for `unit` ("kg" -> "g", "EL" -> "ml", "" -> "pcs"); unknown units come back lowercased."""
    u = (unit or "").strip().lower().rstrip(".")
    return UNITS[u][0] if u in UNITS else u


def normalize(qty: float | None, unit: str | None) -> tuple[float | None, str]:
    """(qty in base unit, base unit)."""
    u = (unit or "").strip().lower().rstrip(".")
    base, factor = UNITS.get(u, (u, 1.0))
    return (None if qty is None else float(qty) * factor), base


def as_written(qty: float | None, unit: str | None) -> tuple[float | None, str]:
    """The amount as the recipe says it: "2 EL" stays (2, "EL"), "1.5 kg" stays (1.5, "kg"). Only other
    spellings of a base unit become that unit ("Gramm" -> "g", "Stück" -> "pcs"): no amount changes."""
    raw = " ".join((unit or "").split()).rstrip(".")
    base, factor = UNITS.get(raw.lower(), (raw.lower(), 1))
    return (None if qty is None else round(float(qty), 3)), (base if factor == 1 else raw)


def convert(qty: float, unit: str, to: str) -> float | None:
    """`qty unit` expressed in `to`, or None when the units are not convertible."""
    q, base = normalize(qty, unit)
    tbase, tfactor = UNITS.get(to.strip().lower(), (to.strip().lower(), 1.0))
    if base != tbase or q is None:
        return None
    return q / tfactor


def fmt_qty(qty: float | None, unit: str) -> str:
    """Readable quantity of a base-unit amount: 1500 g -> "1.5 kg", 3 pcs -> "3 Stk"."""
    if qty is None:
        return ""
    if unit == "g" and qty >= 1000:
        qty, unit = qty / 1000, "kg"
    elif unit == "ml" and qty >= 1000:
        qty, unit = qty / 1000, "l"
    n = f"{round(qty, 2):g}"
    return f"{n} {DISPLAY.get(unit, unit)}".strip()


_ITEM_RE = re.compile(r"^\s*(\d+(?:[.,]\d+)?)\s*([a-zA-ZäöüÄÖÜ]+\.?)?\s+(.+)$")


def parse_item(text: str) -> tuple[str, float | None, str | None]:
    """ "2 l Milch" -> ("Milch", 2, "l"); "500g Reis" -> ("Reis", 500, "g"); "6 Eier" -> ("Eier", 6, None)."""
    text = " ".join(text.split())
    m = _ITEM_RE.match(text)
    if not m:
        return text, None, None
    qty = float(m.group(1).replace(",", "."))
    unit, rest = m.group(2), m.group(3)
    if unit and unit.lower().rstrip(".") not in UNITS:  # "6 Eier": the word is the name, no unit
        return f"{unit} {rest}", qty, None
    return rest, qty, unit


_UMLAUTS = str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss"})
_SUFFIXES = ("en", "er", "n", "s", "e")


def name_key(name: str) -> str:
    """Case-, umlaut- and punctuation-insensitive key ("Äpfel" == "aepfel")."""
    s = name.strip().lower().translate(_UMLAUTS)
    return " ".join(re.sub(r"[^a-z0-9]+", " ", s).split())


def stem(key: str) -> str:
    """Crude singular for German/English plurals: Tomaten/Tomate -> tomat, Eier -> ei, eggs -> egg."""
    words = key.split()
    if not words:
        return key
    last = words[-1]
    for suf in _SUFFIXES:
        if last.endswith(suf) and len(last) - len(suf) >= 2:
            last = last[: -len(suf)]
            break
    return " ".join([*words[:-1], last])
