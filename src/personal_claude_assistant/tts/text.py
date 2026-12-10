"""Turn a chat reply into something worth reading aloud, and pick the voice language."""

from __future__ import annotations

import re

_CODE_BLOCK = re.compile(r"```.*?(```|\Z)", re.S)
_IMAGE = re.compile(r"!\[([^\]]*)\]\([^)]*\)")
_LINK = re.compile(r"\[([^\]]+)\]\([^)]*\)")
_URL = re.compile(r"(?:https?://|www\.)\S+", re.I)
_HTML = re.compile(r"<[^>\n]+>")
_EMOJI = re.compile("[\U0001f000-\U0001faff☀-➿⌀-⏿⬀-⯿️‍⃣\U000e0020-\U000e007f]")
_TABLE_SEP = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$")
_LEAD = re.compile(r"^\s*(?:#{1,6}\s+|>\s?|[-*+•]\s+|\d+[.)]\s+)")
_EMPH = re.compile(r"(\*{1,3}|_{1,3}|~~)(?=\S)(.+?)(?<=\S)\1")

DE_WORDS = frozenset(
    "der die das und ist nicht ein eine einen mit für auf dem den des von zu im ich du er sie es wir ihr "
    "aber oder auch noch wie was wenn dann hier heute morgen bitte danke kein keine wird werden sind war "
    "habe hast hat haben kann können muss soll gibt schon nur sehr mehr über nach bei aus um an als".split()
)
EN_WORDS = frozenset(
    "the and is are not a an with for on of to in i you he she it we they but or also still how what if then "
    "here today tomorrow please thanks no will was were have has had can could must should there just very "
    "more about after at from as this that your my be been do does".split()
)
_WORD = re.compile(r"[a-zäöüß]+")


def clean_for_speech(text: str, max_chars: int = 1500) -> str:
    """Markdown, emoji, code and URLs removed; tables read row by row; cut at `max_chars` with "…"."""
    text = _CODE_BLOCK.sub(" ", text)
    text = _IMAGE.sub(r"\1", text)
    text = _LINK.sub(r"\1", text)
    text = _URL.sub("", text)
    text = _HTML.sub("", text)
    lines: list[str] = []
    for raw in text.splitlines():
        if _TABLE_SEP.match(raw) and "-" in raw:
            continue
        line = _LEAD.sub("", raw)
        if line.count("|") >= 2 or line.strip().startswith("|"):
            line = ", ".join(c.strip() for c in line.strip().strip("|").split("|") if c.strip())
        lines.append(line.strip())
    out = "\n".join(lines)
    for _ in range(2):  # nested emphasis
        out = _EMPH.sub(r"\2", out)
    out = out.replace("`", "")
    out = _EMOJI.sub("", out)
    out = re.sub(r"[ \t]+", " ", out)
    out = re.sub(r"\s*\n\s*", "\n", out).strip()
    out = re.sub(r"\(\s*\)", "", out)
    if len(out) > max_chars:
        cut = out[:max_chars]
        space = cut.rfind(" ")
        out = (cut[:space] if space > max_chars * 0.6 else cut).rstrip(" ,;:.\n") + "…"
    return out


def pick_language(text: str, available: list[str]) -> str | None:
    """Reply language among the configured voices: German vs English by stop words and umlauts
    (ties go to German when it is available). None when no voice is configured."""
    if not available:
        return None
    if len(available) == 1:
        return available[0]
    words = _WORD.findall(text.lower())
    de = sum(w in DE_WORDS for w in words) + 2 * len(re.findall(r"[äöüß]", text.lower()))
    en = sum(w in EN_WORDS for w in words)
    want = "en" if en > de else "de"
    if want in available:
        return want
    return available[0]
