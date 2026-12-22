# ruff: noqa: E501
"""Placeholder redaction for the one Claude call per opened mail, and the local fill-back.

Personal data (names, mail addresses, phone numbers, IBANs, street addresses, postcodes, links) is replaced
by numbered placeholders like ``[NAME_1]``; the same value always gets the same placeholder. The mapping stays
in memory on the server; ``restore`` puts the values back into Claude's reply before the user sees it."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")
_URL = re.compile(r"(?i)(?:https?://|(?<![\w@./-])www\.(?=[\w-]+\.))[^\s<>\"')\]]+")
"""Links, also in capitals and without a scheme (`www.example.org/kunde/4711`)."""
_IBAN = re.compile(
    r"\b(?:[A-Z]{2}\d{2}(?: ?[A-Z0-9]{4}){3,7}(?: ?[A-Z0-9]{1,3})?|[a-z]{2}\d{2}(?: ?\d{4}){3,7}(?: ?\d{1,3})?)\b"
)
"""A lower-case country code counts only in front of digits alone (`de89 3704 …`), so prose stays."""
_PHONE = re.compile(
    r"(?<![\w/])(?<!\d[.,])(?:\+\d{1,3}[\s./-]?(?:\(0\)\s?|\(\d{2,5}\)[\s/-]?)?|\(0\d{1,5}\)[\s/-]?|0)\d{2,5}"
    r"(?:(?:[ \t]?[./-][ \t]?|\s)?\d{2,}){1,4}(?![\w/])"
)
"""Also the forms signatures use: `(030) 1234567`, `+49 (0) 151 2345678`, `030 / 123 45 67`, `+49.151.2345678`."""
_STREET = re.compile(
    r"\b[A-ZÄÖÜ][a-zäöüß]+(?:-[A-ZÄÖÜ]?[a-zäöüß]+)*(?:straße|strasse|str\.|weg|allee|platz|gasse|ring|damm|ufer)"
    r"\s+\d+\s?[a-zA-Z]?\b|\b[A-ZÄÖÜ][a-zäöüß]+ (?:Straße|Strasse|Str\.|Weg|Allee|Platz|Gasse|Ring)\s+\d+\s?[a-zA-Z]?\b"
    r"|\b\d+\s+[A-Z][a-z]+(?:\s[A-Z][a-z]+)*\s(?:Street|St\.|Road|Rd\.|Avenue|Ave\.|Lane|Way)\b"
)
_STREET_LINE = re.compile(
    r"(?m)(?:^|(?<=[,;:|•·]))[ \t]*((?:[A-ZÄÖÜ][\w.-]*)(?: [\w.-]+){0,3} \d{1,3}(?: ?[a-zA-Z])?)"
    r"(?=[ \t]*[,;|•·\n][ \t]*(?:D-)?\d{5}\s+[A-ZÄÖÜ])"
)
"""A street without a telling ending, known by the postcode and town that follow it (`Am Markt 5, 12345 Town`,
`Unter den Linden 77` on the line above). Only at the start of a line or after a separator, and with a house
number of up to three digits: a year in front of a postcode is a date, which the model needs."""
_POSTCODE = re.compile(r"\b\d{5}\s+[A-ZÄÖÜ][a-zäöüß]+(?:[- ][A-ZÄÖÜ][a-zäöüß]+)*\b")
_WORD = "[A-ZÀ-ÖØ-ÞĀ-ſ][a-zß-öø-ÿĀ-ſ]+"
"""A capitalised word; Latin letters with accents count too (René, Çelik, Łukasz)."""
_NAME = rf"{_WORD}(?:[- ]{_WORD})?"
_FULL_NAME = rf"{_WORD}(?:[- ]{_WORD}){{0,2}}"
_SALUTATION = r"(?:Frau|Herrn|Herr|Mrs\.?|Mr\.?|Ms\.?)"
_TITLE = r"(?:(?:Prof|Dr|Dipl|Ing|Mag|med|rer|nat|jur|phil)\.?(?:-|\s+))*"
"""Titles in front of a name are skipped so that the name behind them is found (`Herr Prof. Dr. Muster`)."""
_PARTICLE = r"(?:(?:von|van|de|del|der|den|zu|zur|vom|ten)\s+){0,2}"
_GREETING = re.compile(
    rf"(?:\b(?:Hallo|Hi|Hey|Liebe|Lieber|Moin|Servus|Dear|Hello|Guten (?:Morgen|Tag|Abend))\s+(?:{_SALUTATION}\s+)?"
    rf"|\bSehr geehrte[rs]?\s+{_SALUTATION}\s+|\b{_SALUTATION}\s+|\b(?=(?:Prof|Dr)\.?\s))"
    rf"{_TITLE}{_PARTICLE}({_NAME})"
)
"""A name after a greeting or a form of address; academic titles in between are skipped
(`Frau Dr. Beispiel`, `Herr Prof. Dr. Beispiel`)."""
_SIGNOFF = re.compile(
    r"\b(?:Grüße|Grüßen|Grüsse|Grüssen|Gruesse|Gruessen|Gruß|Gruss|Greetings|Regards|Best|Cheers|Danke|Thanks"
    r"|Sincerely|Herzlichst|LG|VG|MfG)[,!.]?[ \t]*\n+[ \t]*(?:i\.\s?[AV]\.\s+)?"
    rf"(?:(?:Dein|Deine|Euer|Eure|Ihr|Ihre)\s+)?{_TITLE}({_NAME})[ \t]*(?:\n|$)"
)
_SIGNOFF_INLINE = re.compile(
    rf"\b(?:Grüße|Grüsse|Gruesse|Gruß|Gruss|LG|VG)[,!.]?[ \t]+({_NAME})[ \t]*(?:\n|$)"
)
"""`Gruß Max` at the end of a line."""
_QUOTE_HEAD = re.compile(
    rf"""(?m)(?:\bschrieb\s+|^(?:Von|From|An|To|Cc):[ \t]*"?)({_FULL_NAME})"?[ \t]*[<:\[]"""
)
"""The line above a quoted mail: `Am … schrieb Erika Muster <…>:`, `Von: Erika Muster <…>`."""
_QUOTE_WROTE = re.compile(rf"\b({_FULL_NAME})[ \t]+(?:<[^>\n]*>[ \t]*)?wrote:")
_NAME_PART = re.compile(r"[^\W\d_]+(?:['’-][^\W\d_]+)*")
_NAME_PATTERNS = (_GREETING, _SIGNOFF, _SIGNOFF_INLINE, _QUOTE_HEAD, _QUOTE_WROTE)
_PLACEHOLDER = re.compile(r"\[(NAME|EMAIL|TEL|IBAN|ADRESSE|PLZ|LINK)_(\d+)\]")
_GAP = re.compile(r"\[[^\[\]\n]{0,30}\?+\s*\]|\[\s*(?:\.{2,}|…|_{2,}|[xX]{2,})\s*\]")
"""What a draft leaves for the user to fill in: [?], [date?], [...], [___]."""
_NOT_NAMES = {"Sie", "Du", "Ihr", "Ihnen", "Team", "Kunde", "Kundin", "Mieterinnen", "Mieter", "Damen", "Herren",
              "Grüße", "Freundliche", "Viele", "Beste", "Liebe", "Prof", "Ihre", "Ihren", "Wir", "Ich", "Vielen",
              "Danke", "Bitte", "Anbei", "Der", "Die", "Das", "The", "Your", "Thanks", "Please", "She", "They", "You", "Sir", "Madam",
              "All", "Everyone", "Alle", "Zusammen", "Kolleginnen", "Kollegen", "Nachbarn", "Eltern"}  # fmt: skip
_PARTICLES = {"von", "van", "der", "den", "dem", "des", "del", "zur", "zum", "ten", "ter", "bin", "dos", "das",
              "los", "las", "les", "und", "and", "the", "for", "für", "bei", "mit"}  # fmt: skip
"""Name particles and joining words in display names: ordinary words, never masked on their own (the whole
name still is)."""


@dataclass
class Redaction:
    text: str
    mapping: dict[str, str] = field(default_factory=dict)
    """placeholder -> original value."""

    def kinds(self) -> dict[str, int]:
        """How many values of each kind were replaced (shown to the user; never the values)."""
        out: dict[str, int] = {}
        for ph in self.mapping:
            kind = ph[1:].split("_")[0]
            out[kind] = out.get(kind, 0) + 1
        return out

    def restore(self, text: str) -> str:
        return restore(text, self.mapping)


class Redactor:
    def __init__(self, names: list[str] | None = None) -> None:
        self.names = [n.strip() for n in names or [] if len(n.strip()) >= 2]
        self.mapping: dict[str, str] = {}
        self._by_value: dict[tuple[str, str], str] = {}
        self._counts: dict[str, int] = {}

    def _ph(self, kind: str, value: str) -> str:
        key = (kind, value)
        if key not in self._by_value:
            self._counts[kind] = self._counts.get(kind, 0) + 1
            ph = f"[{kind}_{self._counts[kind]}]"
            self._by_value[key] = ph
            self.mapping[ph] = value
        return self._by_value[key]

    def _sub(self, pattern: re.Pattern[str], kind: str, text: str, group: int = 0) -> str:
        def repl(m: re.Match[str]) -> str:
            if group == 0:
                return self._ph(kind, m.group(0))
            value = m.group(group)
            if kind == "NAME" and value in _NOT_NAMES:
                return m.group(0)
            s, e = m.start(group) - m.start(0), m.end(group) - m.start(0)
            whole = m.group(0)
            return whole[:s] + self._ph(kind, value) + whole[e:]

        return pattern.sub(repl, text)

    def redact(self, text: str) -> str:
        # links and mail addresses first (they contain digits and names), then numbers, then names
        text = self._sub(_URL, "LINK", text)
        text = self._sub(_EMAIL, "EMAIL", text)
        text = self._sub(_IBAN, "IBAN", text)
        text = self._sub(_STREET, "ADRESSE", text)
        text = self._sub(_STREET_LINE, "ADRESSE", text, group=1)
        text = self._sub(_POSTCODE, "PLZ", text)
        text = self._sub(_PHONE, "TEL", text)
        found = [m.group(1) for p in _NAME_PATTERNS for m in p.finditer(text) if m.group(1) not in _NOT_NAMES]
        for name in sorted({*self.names, *found}, key=len, reverse=True):
            # the words of a name without the punctuation a From header adds ("Muster, Alex")
            for part in dict.fromkeys([name, *re.split(r"[\s,;()\"'<>]+", name)]):
                if len(part) < 3 or part in _NOT_NAMES or part.lower() in _PARTICLES or part.startswith("["):
                    continue
                # also as letterheads and address lines write it (MUSTER) and, for a name that came
                # in another case (a From header), capitalized; each spelling keeps its own
                # placeholder, so the fill-back gives the text back as it was
                spellings = "|".join(
                    re.escape(s) for s in dict.fromkeys([part, part.upper(), part.capitalize()])
                )
                text = re.sub(
                    rf"(?<![\w\[])(?:{spellings})(?!\w)", lambda m: self._ph("NAME", m.group(0)), text
                )
        return text


def redact(text: str, names: list[str] | None = None) -> Redaction:
    """One-shot redaction of `text`; `names` (sender, you, family) are always replaced."""
    r = Redactor(names)
    out = r.redact(text)
    return Redaction(out, {ph: v for ph, v in r.mapping.items() if ph in out})


def redact_many(parts: list[str], names: list[str] | None = None) -> tuple[list[str], dict[str, str]]:
    """Several texts with one shared mapping (subject + body)."""
    r = Redactor(names)
    out = [r.redact(p) for p in parts]
    return out, {ph: v for ph, v in r.mapping.items() if any(ph in o for o in out)}


def restore(text: str, mapping: dict[str, str]) -> str:
    """Fills the placeholders back in (unknown placeholders stay as they are)."""
    return _PLACEHOLDER.sub(lambda m: mapping.get(m.group(0), m.group(0)), text)
