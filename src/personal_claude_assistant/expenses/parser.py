# ruff: noqa: E501
"""Local parser for a chat sentence (E20), English and German; no model.

"I paid 42.50 for groceries, split 50/50, yesterday" / "ich hab 42,50 für Einkauf bezahlt, nur ich" /
"Sam paid 30 for pizza, 12 for my wine, rest 50/50". Returns None for anything odd; the model then fills
the structured fields of `expense_add` itself. The split is abstract (names unresolved, ratio in member order
"me first"); the service maps it onto the group's members."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, timedelta

AMT = r"(?:\d{1,3}(?:[.,]\d{3})+(?:[.,]\d{1,2})?|\d+(?:[.,]\d{1,2})?)"
CUR = r"(?:€|\$|£|eur(?:os?)?|usd|dollars?|gbp|pounds?|chf|francs?)"
CURRENCIES = {
    "€": "EUR", "eur": "EUR", "euro": "EUR", "euros": "EUR", "$": "USD", "usd": "USD", "dollar": "USD",
    "dollars": "USD", "£": "GBP", "gbp": "GBP", "pound": "GBP", "pounds": "GBP", "chf": "CHF",
    "franc": "CHF", "francs": "CHF",
}  # fmt: skip
NOT_NAMES = {"just", "have", "ive", "i've", "also", "then", "and", "we", "wir", "schon", "gerade", "nur"}

_PAYER = r"(?:(?P<who>[^\W\d_]+)\s+)?"
_EN = re.compile(
    rf"^\s*{_PAYER}(?:(?:have|had|just|'ve)\s+)*(?P<verb>paid|spent|bought)\s+(?P<amt>{AMT})\s*(?P<cur>{CUR})?"
    r"\s*(?:(?:for|on)\s+)?(?P<rest>.*)$",
    re.IGNORECASE,
)
_REFUND_EN = re.compile(
    rf"^\s*(?:i\s+)?(?:got\s+|received\s+)?(?:a\s+)?refund(?:ed)?\s+(?:of\s+)?(?P<amt>{AMT})\s*(?P<cur>{CUR})?"
    r"\s*(?:(?:for|on)\s+)?(?P<rest>.*)$",
    re.IGNORECASE,
)
_REFUND_DE = re.compile(
    rf"^\s*(?:ich\s+)?(?:hab(?:e)?\s+)?(?:eine\s+)?(?:erstattung|rückerstattung|rueckerstattung)\s+"
    rf"(?:von\s+)?(?P<amt>{AMT})\s*(?P<cur>{CUR})?\s*(?:(?:für|fuer)\s+)?(?P<rest>.*)$",
    re.IGNORECASE,
)
_DE = re.compile(
    rf"^\s*{_PAYER}(?:(?:hab|habe|hat|haben)\s+)(?:(?:gerade|eben|schon)\s+)?(?P<amt>{AMT})\s*(?P<cur>{CUR})?"
    r"\s*(?:(?:für|fuer|bei|im|in|beim)\s+)?(?P<rest>.*?)\s*\b(?:bezahlt|gezahlt|ausgegeben)\b(?P<tail>.*)$",
    re.IGNORECASE,
)
_DE2 = re.compile(
    rf"^\s*{_PAYER}(?:zahlte|bezahlte)\s+(?P<amt>{AMT})\s*(?P<cur>{CUR})?\s*(?:(?:für|fuer)\s+)?(?P<rest>.*)$",
    re.IGNORECASE,
)
_DATE_WORDS = {
    "today": 0, "heute": 0, "yesterday": -1, "gestern": -1, "vorgestern": -2, "day before yesterday": -2,
}  # fmt: skip
_DATE_RE = re.compile(
    r"\b(?P<w>day before yesterday|yesterday|today|heute|gestern|vorgestern)\b"
    r"|\b(?P<iso>\d{4}-\d{2}-\d{2})\b|\b(?P<dm>\d{1,2}\.\d{1,2}\.(?:\d{2,4})?)(?!\d)",
    re.IGNORECASE,
)
_RATIO = re.compile(r"(?<![\d.,])(\d{1,3}(?:\s*/\s*\d{1,3})+)(?![\d.,])")
_ONLY_ME = re.compile(
    r"\b(?:only\s+me|just\s+me|for\s+me\s+only|nur\s+ich|nur\s+für\s+mich|nur\s+fuer\s+mich|nur\s+mich)\b",
    re.I,
)
_ONLY_OTHER = re.compile(
    r"\b(?:only|just|nur)\s+(?:for\s+|für\s+|fuer\s+)?(?!me\b|mich\b|ich\b)(?P<n>[^\W\d_]+)\b", re.I
)
_EQUAL = re.compile(
    r"\b(?:split(?:\s+it)?\s+equally|equal(?:ly)?|evenly|half(?:\s+and\s+half)?|zu\s+gleichen\s+teilen|gleich|halbe[/ ]halbe|je\s+die\s+hälfte)\b",
    re.I,
)
_SPLIT_WORD = re.compile(r"\b(?:split|geteilt|aufgeteilt|teilen)\b", re.I)
_FIXED = re.compile(rf"^\s*(?P<amt>{AMT})\s*(?P<cur>{CUR})?\s*(?:for|für|fuer)\s+(?P<label>.+?)\s*$", re.I)
_REST = re.compile(
    r"^\s*(?:rest|the\s+rest|den\s+rest|der\s+rest|remaining|remainder)\b\s*(?P<spec>.*)$", re.I
)


@dataclass
class Parsed:
    amount_cents: int
    currency: str | None
    description: str
    kind: str = "expense"  # expense | income
    payer: str | None = None  # None: me; otherwise a name as typed
    day: date | None = None
    split: dict = field(default_factory=dict)
    """{} = group default; {"kind": "equal"|"only_me"|"only", "who": n}; {"kind": "ratio", "values": [..]};
    {"kind": "mixed", "fixed_cents": n, "fixed_for": label, "rest": <split>}"""


def parse_amount(text: str) -> int:
    """'42.50', '42,50', '1.234,56', '1,234.56', '42' -> cents."""
    t = text.strip()
    m = re.fullmatch(r"(\d{1,3}(?:[.,]\d{3})+)(?:([.,])(\d{1,2}))?", t)
    if m:
        whole = re.sub(r"[.,]", "", m.group(1))
        frac = m.group(3) or ""
        if m.group(2) is None and not _is_thousands_sep(m.group(1)):
            raise ValueError(text)
        return int(whole) * 100 + int(frac.ljust(2, "0") or 0)
    m = re.fullmatch(r"(\d+)(?:[.,](\d{1,2}))?", t)
    if not m:
        raise ValueError(f"bad amount {text!r}")
    return int(m.group(1)) * 100 + int((m.group(2) or "").ljust(2, "0") or 0)


def _is_thousands_sep(s: str) -> bool:
    return bool(re.fullmatch(r"\d{1,3}(?:[.,]\d{3})+", s))


def currency_code(token: str | None) -> str | None:
    return CURRENCIES.get((token or "").casefold()) if token else None


def parse_day(text: str, today: date) -> date | None:
    m = _DATE_RE.search(text)
    if not m:
        return None
    if m.group("w"):
        return today + timedelta(days=_DATE_WORDS[m.group("w").casefold()])
    if m.group("iso"):
        try:
            return date.fromisoformat(m.group("iso"))
        except ValueError:
            return None
    parts = [p for p in m.group("dm").split(".") if p]
    try:
        d, mo = int(parts[0]), int(parts[1])
        y = int(parts[2]) if len(parts) > 2 else today.year
        day = date(y + 2000 if y < 100 else y, mo, d)
        if len(parts) == 2 and day - today > timedelta(days=31):
            day = day.replace(year=day.year - 1)  # "31.12." said in January: money already spent
        return day
    except ValueError:
        return None


def _strip(pattern: re.Pattern[str], text: str) -> str:
    return re.sub(r"\s+", " ", pattern.sub(" ", text, count=1)).strip(" ,;.-")


def _ratio(text: str) -> list[float] | None:
    m = _RATIO.search(text)
    if not m:
        return None
    vals = [float(x) for x in re.split(r"\s*/\s*", m.group(1))]
    return vals if len(vals) >= 2 and sum(vals) > 0 else None


def _parse_split(text: str) -> dict:
    """The split a modifier clause names ({} = nothing found)."""
    if _ONLY_ME.search(text):
        return {"kind": "only_me"}
    vals = _ratio(text)
    if vals:
        return {"kind": "ratio", "values": vals}
    if _EQUAL.search(text) or re.fullmatch(r"\s*(?:split|geteilt)\s*", text, re.I):
        return {"kind": "equal"}
    m = _ONLY_OTHER.search(text)
    if m and not _SPLIT_WORD.search(m.group("n")):
        return {"kind": "only", "who": m.group("n")}
    return {}


def _modifier(clause: str, out: Parsed, today: date) -> bool:
    """Apply one comma clause (date / split / fixed part); False when it is not a modifier."""
    low = clause.strip()
    if not low:
        return True
    r = _REST.match(low)
    fx = _FIXED.match(low)
    if fx and not r:
        out.split = {
            "kind": "mixed",
            "fixed_cents": parse_amount(fx.group("amt")),
            "fixed_for": fx.group("label"),
            "rest": out.split.get("rest") or {"kind": "equal"},
        }
        return True
    if r:
        rest = _parse_split(r.group("spec")) or {"kind": "equal"}
        if out.split.get("kind") == "mixed":
            out.split["rest"] = rest
        else:
            out.split = {"kind": "mixed", "fixed_cents": 0, "fixed_for": "", "rest": rest}
        return True
    d = parse_day(low, today)
    sp = _parse_split(low)
    if d and (not sp and len(_DATE_RE.sub("", low).strip(" .,")) <= 3):
        out.day = d
        return True
    if sp:
        if out.split.get("kind") == "mixed":
            out.split["rest"] = sp
        else:
            out.split = sp
        return True
    return False


def _tail_modifiers(desc: str, out: Parsed, today: date) -> str:
    """Peel a date and a split phrase off the end of the description (no commas used)."""
    if (d := parse_day(desc, today)) is not None and out.day is None:
        out.day = d
        desc = _strip(_DATE_RE, desc)
    for pat in (_ONLY_ME, _SPLIT_WORD):
        if (m := pat.search(desc)) is not None:
            tail = desc[m.start() :]
            sp = _parse_split(tail) or ({"kind": "equal"} if pat is _SPLIT_WORD else {})
            if sp:
                out.split = out.split or sp
                desc = desc[: m.start()].strip(" ,;.-")
    if (m := _RATIO.search(desc)) is not None:
        out.split = out.split or {"kind": "ratio", "values": _ratio(desc) or []}
        desc = _strip(_RATIO, desc)
        desc = re.sub(
            r"\b(?:split|geteilt|im\s+verhältnis|im\s+verhaeltnis)\s*$", "", desc, flags=re.I
        ).strip(" ,;.-")
    return desc


def parse_expense(text: str, today: date | None = None) -> Parsed | None:
    """Parse one sentence, or None when it does not look like "who paid how much for what"."""
    today = today or date.today()
    s = text.strip().rstrip("!")
    if not s:
        return None
    kind = "expense"
    m = _DE.match(s) or _DE2.match(s) or _EN.match(s)
    if m is None:
        m = _REFUND_EN.match(s) or _REFUND_DE.match(s)
        kind = "income"
    if m is None:
        return None
    g = m.groupdict()
    who = (g.get("who") or "").strip()
    if who.casefold() in NOT_NAMES:
        who = ""
    if who.casefold() in ("i", "ich"):
        who = ""
    if g.get("verb") and g["verb"].casefold() == "bought" and not who and not g.get("rest"):
        return None
    try:
        cents = parse_amount(g["amt"])
    except ValueError:
        return None
    if cents <= 0:
        return None
    rest = (g.get("rest") or "").strip()
    tail = (g.get("tail") or "").strip()
    first, *mods = (rest + ("," + tail if tail else "")).replace(";", ",").split(",")
    out = Parsed(cents, currency_code(g.get("cur")), "", kind, who or None)
    leftover: list[str] = []
    for clause in mods:
        if not _modifier(clause, out, today):
            leftover.append(clause.strip())
    desc = _tail_modifiers(first.strip(), out, today)
    desc = re.sub(r"^(?:the|a|an|den|die|das|dem|eine?n?|some)\s+", "", desc, flags=re.I)
    desc = re.sub(r"\s+(?:bezahlt|gezahlt|on|am|at|vom)$", "", desc, flags=re.I).strip(" ,.;-")
    out.description = " ".join(filter(None, [desc, *leftover])) or "Expense"
    return out
