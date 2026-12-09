"""Report contract for delegated agents: a fenced ``REPORT`` block at the end of the final message."""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field

REPORT_SPEC = (
    "End your final message with this block (keys in this order; lists max ~15 lines):\n"
    "```\nREPORT\nstatus: done|partial|failed\nheadline: <one line>\n"
    "counts: key=value, key=value (or none)\nactions:\n- <what you did>\n"
    "needs_user:\n- <decision/question for the user> (or none)\nnext:\n- <optional>\n```"
)

_KEYS = ("status", "headline", "counts", "actions", "needs_user", "next")
_LISTS = ("actions", "needs_user", "next")
_FENCE = re.compile(r"```[a-zA-Z]*\s*\n\s*REPORT\s*\n(.*?)```", re.S)
_NONE = {"", "none", "-", "n/a", "nothing", "keine"}
STATUSES = ("done", "partial", "failed")


@dataclass
class Report:
    status: str = "done"
    headline: str = ""
    counts: dict[str, str] = field(default_factory=dict)
    actions: list[str] = field(default_factory=list)
    needs_user: list[str] = field(default_factory=list)
    next: list[str] = field(default_factory=list)
    details: str = ""
    """Text outside the REPORT block (or the whole text when there is no block)."""
    structured: bool = False

    def to_json(self) -> str:
        return json.dumps(asdict(self), ensure_ascii=False)

    @classmethod
    def from_json(cls, raw: str | None) -> Report | None:
        if not raw:
            return None
        try:
            data = json.loads(raw)
        except ValueError:
            return None
        if not isinstance(data, dict):
            return None
        return cls(**{k: v for k, v in data.items() if k in cls.__dataclass_fields__})


def _counts(text: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for part in re.split(r"[,;]", text):
        k, sep, v = part.partition("=")
        if not sep:
            k, sep, v = part.partition(":")
        if sep and k.strip():
            out[k.strip()] = v.strip()
    return out


def _parse_block(body: str) -> dict[str, object]:
    fields: dict[str, object] = {}
    current: str | None = None
    for line in body.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        key, sep, value = stripped.partition(":")
        key = key.strip().lower().replace(" ", "_")
        if sep and key in _KEYS and not stripped.startswith("-"):
            current = key
            value = value.strip()
            if key in _LISTS:
                fields[key] = [] if value.lower() in _NONE else [value.lstrip("- ").strip()]
            else:
                fields[key] = value
            continue
        if current in _LISTS:
            item = stripped.lstrip("-*• ").strip()
            if item and item.lower() not in _NONE:
                fields.setdefault(current, [])
                fields[current].append(item)  # type: ignore[union-attr]
    return fields


def parse_report(text: str | None) -> Report:
    """Tolerant: a missing or broken block gives the whole text as details (first line = headline)."""
    text = (text or "").strip()
    matches = list(_FENCE.finditer(text))
    if not matches:
        tail = re.search(r"(?:^|\n)REPORT\s*\n(.*)$", text, re.S)  # unfenced block at the end
        if tail is None:
            first = next((ln.strip(" #*") for ln in text.splitlines() if ln.strip()), "")
            return Report(headline=first[:200], details=text)
        body, details = tail.group(1), text[: tail.start()].strip()
    else:
        m = matches[-1]
        body, details = m.group(1), (text[: m.start()] + text[m.end() :]).strip()
    f = _parse_block(body)
    status = str(f.get("status", "done")).split("|")[0].strip().lower()
    counts_raw = str(f.get("counts", ""))
    return Report(
        status=status if status in STATUSES else "done",
        headline=str(f.get("headline", "")).strip()[:300] or details.split("\n", 1)[0][:200],
        counts={} if counts_raw.lower() in _NONE else _counts(counts_raw),
        actions=list(f.get("actions", []))[:30],  # type: ignore[arg-type]
        needs_user=list(f.get("needs_user", [])),  # type: ignore[arg-type]
        next=list(f.get("next", [])),  # type: ignore[arg-type]
        details=details,
        structured=True,
    )


def counts_text(r: Report) -> str:
    return ", ".join(f"{k}={v}" for k, v in r.counts.items())


def summary_text(r: Report) -> str:
    """Headline + actions: what routines read as ``job.summary``."""
    if not r.structured:
        return r.details
    lines = [r.headline] if r.headline else []
    if r.counts:
        lines.append(counts_text(r))
    lines += [f"- {a}" for a in r.actions]
    if r.needs_user:
        lines.append("Needs you:")
        lines += [f"- {q}" for q in r.needs_user]
    return "\n".join(lines)


def relay_note(job_id: str, agent: str, r: Report) -> str:
    """Compact system note for Jarvis (no full report: it is behind the Details button)."""
    parts = [f"[task {job_id} · {agent} finished] status: {r.status}", f"headline: {r.headline}"]
    if r.counts:
        parts.append(f"counts: {counts_text(r)}")
    if r.needs_user:
        parts.append("needs_user: " + "; ".join(r.needs_user))
    if not r.structured and r.details:
        parts.append("report: " + " ".join(r.details.split())[:400])
    return (
        " | ".join(parts) + "\nTell the user in 1-3 short lines (your voice). A Details button shows the "
        "full report; use task_result for specifics."
    )


def format_result(r: Report) -> str:
    """Parsed fields for the task_result tool."""
    lines = [f"status: {r.status}", f"headline: {r.headline}"]
    if r.counts:
        lines.append(f"counts: {counts_text(r)}")
    for key in _LISTS:
        items = getattr(r, key)
        if items:
            lines.append(f"{key}:")
            lines += [f"- {i}" for i in items]
    return "\n".join(lines)
