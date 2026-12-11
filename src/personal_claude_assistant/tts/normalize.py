"""Spoken forms for things voices read badly: clock times, temperatures, dates, money, units and common
abbreviations, in German and English ("8:12" -> "acht Uhr zwölf" / "eight twelve"). Other languages pass
through unchanged. Runs before every engine (Piper and Qwen3)."""

from __future__ import annotations

import re

# ---- numbers --------------------------------------------------------------------------------------

_DE_ONES = (
    "null eins zwei drei vier fünf sechs sieben acht neun zehn elf zwölf dreizehn vierzehn fünfzehn "
    "sechzehn siebzehn achtzehn neunzehn"
).split()
_DE_TENS = "_ _ zwanzig dreißig vierzig fünfzig sechzig siebzig achtzig neunzig".split()
_EN_ONES = (
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen "
    "sixteen seventeen eighteen nineteen"
).split()
_EN_TENS = "_ _ twenty thirty forty fifty sixty seventy eighty ninety".split()


def _de_below_1000(n: int) -> str:
    """Compound form (1 -> "ein"), as used inside larger numbers."""
    out = ""
    if n >= 100:
        out += ("ein" if n // 100 == 1 else _DE_ONES[n // 100]) + "hundert"
        n %= 100
    if n == 0:
        return out
    if n == 1:
        return out + "eins"
    if n < 20:
        return out + _DE_ONES[n]
    ones = n % 10
    return out + (("ein" if ones == 1 else _DE_ONES[ones]) + "und" if ones else "") + _DE_TENS[n // 10]


def de_number(n: int) -> str:
    """German cardinal in words (up to 999 999 999); 1 -> "eins"."""
    if n < 0:
        return "minus " + de_number(-n)
    if n == 0:
        return "null"
    parts = []
    millions, rest = divmod(n, 1_000_000)
    if millions:
        parts.append("eine Million" if millions == 1 else f"{_de_below_1000(millions)} Millionen")
    thousands, rest = divmod(rest, 1000)
    words = ""
    if thousands:
        words += ("ein" if thousands == 1 else _de_below_1000(thousands)) + "tausend"
    if rest:
        words += _de_below_1000(rest)
    if words:
        parts.append(words)
    return " ".join(parts)


def _de_count(n: int) -> str:
    """Before a noun: 1 -> "ein" ("ein Grad", "ein Uhr")."""
    return "ein" if n == 1 else de_number(n)


def _en_below_1000(n: int) -> str:
    parts = []
    if n >= 100:
        parts.append(f"{_EN_ONES[n // 100]} hundred")
        n %= 100
    if n:
        if n < 20:
            parts.append(_EN_ONES[n])
        else:
            parts.append(_EN_TENS[n // 10] + (f"-{_EN_ONES[n % 10]}" if n % 10 else ""))
    return " ".join(parts)


def en_number(n: int) -> str:
    """English cardinal in words (up to 999 999 999)."""
    if n < 0:
        return "minus " + en_number(-n)
    if n == 0:
        return "zero"
    parts = []
    for size, name in ((1_000_000, "million"), (1000, "thousand")):
        if n >= size:
            parts.append(f"{_en_below_1000(n // size)} {name}")
            n %= size
    if n:
        parts.append(_en_below_1000(n))
    return " ".join(parts)


def de_ordinal(n: int, suffix: str = "") -> str:
    """German ordinal stem + ending: 1 -> "erste", 3 -> "dritte", 20 -> "zwanzigste"; `suffix` "n"/"r"."""
    special = {1: "erste", 3: "dritte", 7: "siebte", 8: "achte"}
    word = special.get(n) or (de_number(n) + ("te" if n < 20 else "ste"))
    return word + suffix


_EN_ORD = {
    "one": "first", "two": "second", "three": "third", "five": "fifth", "eight": "eighth",
    "nine": "ninth", "twelve": "twelfth",
}  # fmt: skip


def en_ordinal(n: int) -> str:
    words = en_number(n)
    head, sep, last = words.rpartition("-") if "-" in words.split(" ")[-1] else words.rpartition(" ")
    if last in _EN_ORD:
        last = _EN_ORD[last]
    elif last.endswith("y"):
        last = last[:-1] + "ieth"
    else:
        last += "th"
    return head + sep + last


def de_year(n: int) -> str:
    if 1100 <= n < 2000:
        hi, lo = divmod(n, 100)
        return de_number(hi) + "hundert" + (_de_below_1000(lo) if lo else "")
    return de_number(n)


def en_year(n: int) -> str:
    if 2000 <= n < 2010:
        return en_number(n)
    if 1100 <= n < 2100:
        hi, lo = divmod(n, 100)
        tail = "hundred" if lo == 0 else (f"oh {_EN_ONES[lo]}" if lo < 10 else en_number(lo))
        return f"{en_number(hi)} {tail}"
    return en_number(n)


def _de_decimal(whole: str, frac: str) -> str:
    out = de_number(int(whole))
    return out + (" Komma " + " ".join(_DE_ONES[int(d)] for d in frac) if frac else "")


def _en_decimal(whole: str, frac: str) -> str:
    out = en_number(int(whole))
    return out + (" point " + " ".join(_EN_ONES[int(d)] for d in frac) if frac else "")


# ---- patterns -------------------------------------------------------------------------------------

_MONTHS_DE = "Januar Februar März April Mai Juni Juli August September Oktober November Dezember".split()
_MONTHS_EN = "January February March April May June July August September October November December".split()

_TIME = re.compile(r"(?<![\d:.,])([01]?\d|2[0-3]):([0-5]\d)(?![\d:])(\s*Uhr\b)?")
_TIME_EN = re.compile(r"(?<![\d:.,])(1[0-2]|0?[1-9]):([0-5]\d)\s*([ap])\.?\s?m\.?(?![a-z])", re.I)
_TIME_UHR = re.compile(r"(?<![\d:.,])([01]?\d|2[0-3])\s+Uhr\b")
_ISO_DATE = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")
_DE_DATE = re.compile(r"(?<![\d.])(\d{1,2})\.(\d{1,2})\.(\d{4}|\d{2}(?!\d))?(?![\d])")
_DE_DAY_MONTH = re.compile(r"(?<![\d.])(\d{1,2})\.\s+(" + "|".join(_MONTHS_DE) + r")\b")
_EN_SLASH_DATE = re.compile(r"(?<![\d/])(\d{1,2})/(\d{1,2})/(\d{4})(?![\d/])")
_DATIVE = re.compile(r"\b(am|vom|zum|bis zum|seit dem|ab dem|dem|im|zum|beim)\s*$", re.I)
_TEMP = re.compile(r"([-−]?)(\d+)(?:[,.](\d+))?\s*°\s*([CF])\b")
_DEG = re.compile(r"([-−]?)(\d+)(?:[,.](\d+))?\s*°(?![CF])")
_MONEY_AFTER = re.compile(r"(\d+)(?:[,.](\d{2}))?\s*(€|EUR\b|\$|USD\b|£)")
_MONEY_BEFORE = re.compile(r"(€|\$|£)\s*(\d+)(?:[.,](\d{2}))?(?!\d)")
_PERCENT = re.compile(r"(\d+)(?:[,.](\d+))?\s*%")

_UNITS = {
    # unit: (German singular, German plural, English singular, English plural)
    "km/h": ("Kilometer pro Stunde", "Kilometer pro Stunde", "kilometre per hour", "kilometres per hour"),
    "m/s": ("Meter pro Sekunde", "Meter pro Sekunde", "metre per second", "metres per second"),
    "kWh": ("Kilowattstunde", "Kilowattstunden", "kilowatt hour", "kilowatt hours"),
    "km": ("Kilometer", "Kilometer", "kilometre", "kilometres"),
    "cm": ("Zentimeter", "Zentimeter", "centimetre", "centimetres"),
    "mm": ("Millimeter", "Millimeter", "millimetre", "millimetres"),
    "kg": ("Kilo", "Kilo", "kilo", "kilos"),
    "ml": ("Milliliter", "Milliliter", "millilitre", "millilitres"),
    "kW": ("Kilowatt", "Kilowatt", "kilowatt", "kilowatts"),
    "min": ("Minute", "Minuten", "minute", "minutes"),
    "Std": ("Stunde", "Stunden", "hour", "hours"),
    "GB": ("Gigabyte", "Gigabyte", "gigabyte", "gigabytes"),
    "MB": ("Megabyte", "Megabyte", "megabyte", "megabytes"),
    "g": ("Gramm", "Gramm", "gram", "grams"),
    "l": ("Liter", "Liter", "litre", "litres"),
    "m": ("Meter", "Meter", "metre", "metres"),
    "h": ("Stunde", "Stunden", "hour", "hours"),
    "s": ("Sekunde", "Sekunden", "second", "seconds"),
}
_UNIT = re.compile(
    r"(?<![\w.,])(\d+)(?:[,.](\d+))?\s?(" + "|".join(re.escape(u) for u in _UNITS) + r")(?![\w/])"
)

_ABBR_DE = [
    (r"\bz\.\s?B\.", "zum Beispiel"), (r"\bu\.\s?a\.", "unter anderem"), (r"\bd\.\s?h\.", "das heißt"),
    (r"\bu\.\s?U\.", "unter Umständen"), (r"\bz\.\s?T\.", "zum Teil"), (r"\bggf\.", "gegebenenfalls"),
    (r"\bbzw\.", "beziehungsweise"), (r"\busw\.", "und so weiter"), (r"\bca\.", "circa"),
    (r"\bevtl\.", "eventuell"), (r"\binkl\.", "inklusive"), (r"\bexkl\.", "exklusive"),
    (r"\bvgl\.", "vergleiche"), (r"\bNr\.", "Nummer"), (r"\bStr\.", "Straße"), (r"\bmind\.", "mindestens"),
    (r"\bmax\.", "maximal"), (r"\bsog\.", "sogenannte"),
    (r"\bMo\.(?=\s)", "Montag"), (r"\bDi\.(?=\s)", "Dienstag"), (r"\bMi\.(?=\s)", "Mittwoch"),
    (r"\bDo\.(?=\s)", "Donnerstag"), (r"\bFr\.(?=\s)", "Freitag"), (r"\bSa\.(?=\s)", "Samstag"),
    (r"\bSo\.(?=\s)", "Sonntag"),
]  # fmt: skip
_ABBR_EN = [
    (r"\be\.\s?g\.", "for example"), (r"\bi\.\s?e\.", "that is"), (r"\betc\.", "et cetera"),
    (r"\bapprox\.", "approximately"), (r"\bvs\.", "versus"), (r"\bNo\.(?=\s*\d)", "number"),
    (r"\bmax\.", "maximum"),
]  # fmt: skip
_ABBR = {
    "de": [(re.compile(p), w) for p, w in _ABBR_DE],
    "en": [(re.compile(p), w) for p, w in _ABBR_EN],
}


# ---- rules ----------------------------------------------------------------------------------------


def _time_de(h: int, m: int) -> str:
    return f"{_de_count(h)} Uhr" + (f" {de_number(m)}" if m else "")


def _time_en(h: int, m: int) -> str:
    if m == 0:
        return f"{en_number(h)} o'clock" if h <= 12 else f"{en_number(h)} hundred"
    return f"{en_number(h)} " + (f"oh {en_number(m)}" if m < 10 else en_number(m))


def _date_de(day: int, month: int, year: str | None, before: str) -> str | None:
    if not (1 <= day <= 31 and 1 <= month <= 12):
        return None
    ending = "n" if _DATIVE.search(before) else ""
    out = f"{de_ordinal(day, ending)} {_MONTHS_DE[month - 1]}"
    if year:
        y = int(year) + (2000 if len(year) == 2 else 0)
        out += f" {de_year(y)}"
    return out


def _date_en(day: int, month: int, year: int | None) -> str | None:
    if not (1 <= day <= 31 and 1 <= month <= 12):
        return None
    out = f"{_MONTHS_EN[month - 1]} {en_ordinal(day)}"
    return out + (f", {en_year(year)}" if year else "")


def _sub_with_context(pattern: re.Pattern[str], text: str, fn) -> str:
    """Like re.sub, but `fn(match, text_before)`; a None result keeps the match as it was."""
    out, last = [], 0
    for m in pattern.finditer(text):
        rep = fn(m, text[: m.start()])
        out.append(text[last : m.start()])
        out.append(m.group(0) if rep is None else rep)
        last = m.end()
    out.append(text[last:])
    return "".join(out)


def _unit_words(lang: str, unit: str, plural: bool) -> str:
    de_s, de_p, en_s, en_p = _UNITS[unit]
    if lang == "de":
        return de_p if plural else de_s
    return en_p if plural else en_s


def _normalize_de(text: str) -> str:
    for pat, word in _ABBR["de"]:
        text = pat.sub(word, text)
    text = _ISO_DATE.sub(lambda m: f"{m.group(3)}.{m.group(2)}.{m.group(1)}", text)
    text = _sub_with_context(
        _DE_DATE, text, lambda m, before: _date_de(int(m.group(1)), int(m.group(2)), m.group(3), before)
    )
    text = _sub_with_context(
        _DE_DAY_MONTH,
        text,
        lambda m, before: (
            f"{de_ordinal(int(m.group(1)), 'n' if _DATIVE.search(before) else '')} {m.group(2)}"
        ),
    )
    text = _TIME.sub(lambda m: _time_de(int(m.group(1)), int(m.group(2))), text)
    text = _TIME_UHR.sub(lambda m: f"{_de_count(int(m.group(1)))} Uhr", text)
    text = re.sub(r"(Uhr(?: \w+)?)\s*[–-]\s*(?=\w+ Uhr)", r"\1 bis ", text)

    def temp(m: re.Match[str]) -> str:
        sign = "minus " if m.group(1) else ""
        num = _de_decimal(m.group(2), m.group(3) or "") if m.group(3) else _de_count(int(m.group(2)))
        return f"{sign}{num} Grad" + (" Fahrenheit" if m.group(4) == "F" else "")

    text = _TEMP.sub(temp, text)
    text = _DEG.sub(
        lambda m: (
            ("minus " if m.group(1) else "")
            + (_de_decimal(m.group(2), m.group(3)) if m.group(3) else _de_count(int(m.group(2))))
            + " Grad"
        ),
        text,
    )

    def money(whole: str, cents: str | None, cur: str) -> str:
        name = {"€": "Euro", "EUR": "Euro", "$": "Dollar", "USD": "Dollar", "£": "Pfund"}[cur]
        out = f"{_de_count(int(whole))} {name}"
        return out + (f" {de_number(int(cents))}" if cents and int(cents) else "")

    text = _MONEY_AFTER.sub(lambda m: money(m.group(1), m.group(2), m.group(3)), text)
    text = _MONEY_BEFORE.sub(lambda m: money(m.group(2), m.group(3), m.group(1)), text)
    text = _PERCENT.sub(lambda m: _de_decimal(m.group(1), m.group(2) or "") + " Prozent", text)
    text = _UNIT.sub(
        lambda m: (
            (_de_decimal(m.group(1), m.group(2)) if m.group(2) else _de_count(int(m.group(1))))
            + " "
            + _unit_words("de", m.group(3), bool(m.group(2)) or int(m.group(1)) != 1)
        ),
        text,
    )
    return text


def _normalize_en(text: str) -> str:
    for pat, word in _ABBR["en"]:
        text = pat.sub(word, text)
    text = _ISO_DATE.sub(
        lambda m: _date_en(int(m.group(3)), int(m.group(2)), int(m.group(1))) or m.group(0), text
    )
    text = _EN_SLASH_DATE.sub(  # day/month/year (European order, as Jarvis writes it)
        lambda m: _date_en(int(m.group(1)), int(m.group(2)), int(m.group(3))) or m.group(0), text
    )
    text = _TIME_EN.sub(
        lambda m: (
            _time_en(int(m.group(1)), int(m.group(2))).replace(" o'clock", "")
            + (" a m" if m.group(3).lower() == "a" else " p m")
        ),
        text,
    )
    text = _TIME.sub(lambda m: _time_en(int(m.group(1)), int(m.group(2))), text)

    def temp(m: re.Match[str]) -> str:
        sign = "minus " if m.group(1) else ""
        num = _en_decimal(m.group(2), m.group(3) or "")
        one = not m.group(3) and m.group(2) == "1"
        return f"{sign}{num} degree{'' if one else 's'}" + (" Fahrenheit" if m.group(4) == "F" else "")

    text = _TEMP.sub(temp, text)
    text = _DEG.sub(
        lambda m: (
            ("minus " if m.group(1) else "")
            + _en_decimal(m.group(2), m.group(3) or "")
            + (" degree" if m.group(2) == "1" and not m.group(3) else " degrees")
        ),
        text,
    )

    def money(whole: str, cents: str | None, cur: str) -> str:
        sing, plur = {"€": ("euro", "euros"), "EUR": ("euro", "euros"), "$": ("dollar", "dollars"),
                      "USD": ("dollar", "dollars"), "£": ("pound", "pounds")}[cur]  # fmt: skip
        n = int(whole)
        out = f"{en_number(n)} {sing if n == 1 else plur}"
        return out + (f" {en_number(int(cents))}" if cents and int(cents) else "")

    text = _MONEY_AFTER.sub(lambda m: money(m.group(1), m.group(2), m.group(3)), text)
    text = _MONEY_BEFORE.sub(lambda m: money(m.group(2), m.group(3), m.group(1)), text)
    text = _PERCENT.sub(lambda m: _en_decimal(m.group(1), m.group(2) or "") + " percent", text)
    text = _UNIT.sub(
        lambda m: (
            _en_decimal(m.group(1), m.group(2) or "")
            + " "
            + _unit_words("en", m.group(3), bool(m.group(2)) or int(m.group(1)) != 1)
        ),
        text,
    )
    return text


def normalize(text: str, lang: str) -> str:
    """Spoken form of `text` for language `lang` ("de", "en"; others unchanged)."""
    if lang == "de":
        return _normalize_de(text)
    if lang == "en":
        return _normalize_en(text)
    return text
