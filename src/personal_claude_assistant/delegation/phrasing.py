"""Plain-words notification texts for sub-agents: approvals, questions, results, progress states.

A notification reads like one from a person: a title ("<Agent> möchte eine E-Mail senden"), one short line
about what it is about, no brackets, no JSON, no emoji pile. Tool inputs are summarised per tool
(Bash: the start of the command, marked when shortened, while the chat and
the inbox show all of it, see `approval_detail`; Write/Edit: the file name; mail: recipient + subject;
web: the domain); an unknown tool falls back to its humanized name. Fixed words come from `core/notice.py`."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from ..core.notice import LANGUAGES, t
from ..diagnostics.redact import hide_home
from .live import scrub, short

SUMMARY_MAX = 90
COMMAND_MAX = 20_000
"""A longer command is cut in the chat too, and says how much is missing."""
BODY_MAX = 200
FENCE = "```"
_EMOJI = re.compile("[\U0001f000-\U0001faff☀-➿⬀-⯿️‍]+")
_BRACKETS = re.compile(r"[\[\]{}]")
_SENTENCE = re.compile(r"(?<=[.!?])\s+")


def base_tool(name: str) -> str:
    """``mcp__mail__send_message`` -> ``send_message``."""
    return name.rsplit("__", 1)[-1] if name.startswith("mcp__") else name


def humanize(name: str) -> str:
    """``send_message`` / ``WebFetch`` -> ``send message`` / ``web fetch``."""
    spaced = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", base_tool(name)).replace("_", " ").replace("-", " ")
    return " ".join(spaced.split()).lower() or name


def _kind(name: str) -> str:
    base = base_tool(name).lower()
    if "mail" in name.lower() and any(w in base for w in ("send", "reply", "forward")):
        return "mail"
    if base == "bash":
        return "shell"
    if base == "write":
        return "write"
    if base in ("edit", "multiedit", "notebookedit"):
        return "edit"
    if base == "websearch":
        return "search"
    if base == "webfetch":
        return "web"
    return "other"


def _file(inp: dict[str, Any]) -> str:
    path = inp.get("file_path") or inp.get("path") or inp.get("notebook_path") or ""
    return Path(str(path)).name or str(path)


def _domain(url: Any) -> str:
    return (urlparse(str(url or "")).hostname or "").removeprefix("www.")


def _first(inp: dict[str, Any], *keys: str) -> str:
    for k in keys:
        v = inp.get(k)
        if isinstance(v, list):
            v = ", ".join(str(x) for x in v[:2])
        if v:
            return " ".join(str(v).split())
    return ""


def approval_action(tool: str, inp: dict[str, Any] | None, lang: str | None = None) -> str:
    """What the agent wants to do, in plain words ("eine E-Mail senden")."""
    kind = _kind(tool)
    if kind == "other":
        return t(lang, "act_other", tool=humanize(tool))
    return t(lang, f"act_{'web' if kind == 'web' else kind}")


def approval_summary(tool: str, inp: dict[str, Any] | None, lang: str | None = None) -> str:
    """One human line about the tool input: never JSON, paths shortened to the file name."""
    inp = inp or {}
    match _kind(tool):
        case "shell":
            text = " ".join(_command(inp).split())
            if len(text) > SUMMARY_MAX:
                mark = f" … ({t(lang, 'shortened')})"
                return text[: SUMMARY_MAX - len(mark)].rstrip() + mark
        case "write" | "edit":
            text = _file(inp)
        case "mail":
            to, subject = _first(inp, "to", "recipient", "recipients"), _first(inp, "subject", "title")
            text = " · ".join(x for x in (f"{t(lang, 'to')} {to}" if to else "", subject) if x)
        case "web":
            text = _domain(inp.get("url"))
        case "search":
            text = _first(inp, "query")
        case _:
            text = humanize(tool)
    if _kind(tool) == "mail":  # the recipient is the point: keep the address, hide only home paths
        return short(hide_home(text), SUMMARY_MAX)
    return short(scrub(text or humanize(tool)), SUMMARY_MAX)


def _command(inp: dict[str, Any]) -> str:
    """The shell command as the approver may see it: secrets masked, and characters that would hide or
    reorder text on the screen written out."""
    text = scrub(str(inp.get("command") or "").strip())
    return "".join(c if c.isprintable() or c in "\n\t" else f"<U+{ord(c):04X}>" for c in text)


def approval_detail(tool: str, inp: dict[str, Any] | None, lang: str | None = None) -> str:
    """What the chat and the inbox show: for a shell command all of it, as a code block (so that `*` or `_`
    is not taken for formatting); for other tools the summary line."""
    text = _command(inp or {}) if _kind(tool) == "shell" else ""
    if not text:
        return approval_summary(tool, inp, lang)
    more = len(text) - COMMAND_MAX
    note = "\n" + t(lang, "command_cut", n=more) if more > 0 else ""
    body = text[:COMMAND_MAX].replace("```", "`\u200b``")  # a fence inside would end the block early
    return f"{FENCE}\n{body}\n{FENCE}{note}"


def approval_title(agent: str, tool: str, inp: dict[str, Any] | None, lang: str | None = None) -> str:
    return t(lang, "approval_title", agent=agent, action=approval_action(tool, inp, lang))


def approval_text(
    agent: str, tool: str, inp: dict[str, Any] | None, lang: str | None = None
) -> tuple[str, str]:
    """(title, body) of an approval notification."""
    return approval_title(agent, tool, inp, lang), approval_summary(tool, inp, lang)


def approval_options(lang: str | None = None) -> dict[str, str]:
    """Button label -> decision. Deny is always there (and last)."""
    return {t(lang, "allow"): "allow", t(lang, "allow_task"): "allow_rest", t(lang, "deny"): "deny"}


def decision_for(label: str, lang: str | None = None) -> str:
    """The decision of a pressed button (any language; unknown = deny)."""
    for code in (lang, *LANGUAGES):
        if (d := approval_options(code).get(label)) is not None:
            return d
    return "deny"


def question_text(agent: str, question: str, lang: str | None = None) -> tuple[str, str]:
    return t(lang, "question_title", agent=agent), clean(question, BODY_MAX * 2)


def clean(text: str, limit: int = BODY_MAX, sentences: int = 2) -> str:
    """Notification body: at most `sentences` short sentences, no brackets / emoji / JSON braces."""
    text = _BRACKETS.sub("", _EMOJI.sub("", scrub(text or "")))
    text = re.sub(r"\s+([.,!?;:])", r"\1", " ".join(text.split()))
    parts = [p for p in _SENTENCE.split(text) if p][:sentences]
    return short(" ".join(parts), limit)


def result_title(agent: str, headline: str, lang: str | None = None, status: str = "done") -> str:
    """``<Agent>: <what is done>``; the headline is the agent's own words, cleaned."""
    what = clean(headline, 80, 1).rstrip(".")
    if not what:
        what = t(lang, {"done": "result_done", "cancelled": "result_cancelled"}.get(status, "result_failed"))
    return t(lang, "result_title", agent=agent, what=what)


_STATE_DE = (
    ("reading", "Liest"),
    ("writing", "Schreibt"),
    ("editing", "Ändert"),
    ("running", "Führt aus:"),
    ("web search", "Sucht im Web"),
    ("fetching", "Ruft ab:"),
    ("searching for", "Durchsucht Dateien"),
    ("finding files", "Sucht Dateien"),
    ("planning", "Plant"),
    ("sub-task", "Teilaufgabe"),
)


def progress_state(step: str, lang: str | None = None) -> str:
    """A short state for the progress entry from a live activity ("reading notes.md" -> "Liest notes.md")."""
    step = " ".join((step or "").split())
    if not step:
        return t(lang, "state_work")
    if " " not in step and "_" in step:  # a raw tool name
        step = step.replace("_", " ")
    if (lang or "de") != "de":
        return short(step[:1].upper() + step[1:], 60)
    low = step.lower()
    for en, de in _STATE_DE:
        if low.startswith(en):
            rest = step[len(en) :].lstrip(": ").strip()
            return short(f"{de} {rest}".strip(), 60)
    return short(step, 60)
