"""Report contract for delegated agents: a fenced ``REPORT`` block at the end of the final message."""

from __future__ import annotations

import json
import re
import textwrap
from dataclasses import asdict, dataclass, field

from ..core.interfaces import Card, CardAccent, CardButton, CardRow, CardSection, CardStat

REPORT_SPEC = (
    "End your final message with this block (keys in this order; lists max ~15 lines):\n"
    "```\nREPORT\nstatus: done|partial|failed\nheadline: <one line>\n"
    "counts: key=value, key=value (or none)\nactions:\n- <what you did>\n"
    "needs_user:\n- <decision/question for the user> (or none)\nnext:\n- <optional>\n```"
)

DRAFT_SPEC = (
    "If you saved an email draft, add this as the LAST section of the REPORT block:\n"
    "draft:\n  uid: <uid of the saved draft in Drafts, or unknown>\n  to: <recipient>\n"
    "  subject: <subject>\n  body: <the draft text, up to ~1200 chars; may span lines>"
)
NEEDS_REPLY_SPEC = (
    "In the REPORT block, before `next:`, add `needs_reply:` with max 3 personal emails that need an "
    "answer from the user (none if none), one per line:\n"
    "- uid=<INBOX uid> | from=<sender name> | subject=<subject> | why=<one short line>"
)
IMPORTANT_SPEC = (
    "In the REPORT block, before `next:`, add `important:` with max 5 emails worth the user's attention "
    "(personal, money/accounts, deadlines, appointments, deliveries that matter; none if none), "
    "one per line:\n"
    "- from=<sender name> | subject=<subject> | why=<one short line>\n"
    "In `counts:` include junk_count=<number of ads, newsletters and promotions>."
)
MODE_NOTES = {"draft": DRAFT_SPEC}
"""Extra task instructions per delegation mode."""

_KEYS = (
    "status", "headline", "counts", "actions", "needs_user", "needs_reply", "important", "items", "next",
    "draft",
)  # fmt: skip
_LISTS = ("actions", "needs_user", "needs_reply", "important", "items", "next")
MAX_ITEMS = 50
_DRAFT_KEYS = ("uid", "to", "cc", "subject", "body")
PREVIEW_CHARS = 1200
_FENCE = re.compile(r"```[a-zA-Z]*\s*\n\s*REPORT\s*\n(.*?)```", re.S)
_NONE = {"", "none", "-", "n/a", "nothing", "keine"}
STATUSES = ("done", "partial", "failed")
# common synonyms agents write; anything else unknown counts as "partial" (never silently "done")
STATUS_ALIASES = {
    "ok": "done",
    "success": "done",
    "complete": "done",
    "completed": "done",
    "error": "failed",
    "fail": "failed",
    "needs_user": "partial",
    "blocked": "partial",
}


@dataclass
class Report:
    status: str = "done"
    headline: str = ""
    counts: dict[str, str] = field(default_factory=dict)
    actions: list[str] = field(default_factory=list)
    needs_user: list[str] = field(default_factory=list)
    next: list[str] = field(default_factory=list)
    needs_reply: list[dict[str, str]] = field(default_factory=list)
    """Mail that needs an answer: uid, from, subject, why."""
    important: list[dict[str, str]] = field(default_factory=list)
    """Mail worth the user's attention: from, subject, why (uid optional)."""
    draft: dict[str, str] | None = None
    """A saved email draft: uid (may be empty), to, subject, body."""
    items: list[dict[str, str]] = field(default_factory=list)
    """Generic report items (``- key=val | key=val``), e.g. job leads; see registry ItemActions."""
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
    for part in re.split(r"[,;]|\s+(?=[\w-]+\s*=)", text):
        k, sep, v = part.partition("=")
        if not sep:
            k, sep, v = part.partition(":")
        if sep and k.strip():
            out[k.strip()] = v.strip()
    return out


def _parse_block(body: str) -> dict[str, object]:
    fields: dict[str, object] = {}
    current: str | None = None
    draft: dict[str, str] | None = None
    in_body = False
    for line in body.splitlines():
        stripped = line.strip()
        if stripped == "END":  # optional end marker
            break
        key, sep, value = stripped.partition(":")
        key = key.strip().lower().replace(" ", "_")
        top = bool(sep) and key in _KEYS and not stripped.startswith("-") and not line[:1].isspace()
        if in_body and draft is not None and not top:
            draft["body"] += "\n" + line.rstrip()
            continue
        if not stripped:
            continue
        if current == "draft" and draft is not None and sep and key in _DRAFT_KEYS and not top:
            draft[key] = value.strip()
            in_body = key == "body"
            continue
        if top and key == "draft":
            current, in_body = "draft", False
            draft = fields["draft"] = {}  # type: ignore[assignment]
            continue
        in_body = False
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


def _fields(text: str) -> dict[str, str]:
    """``from=A | subject=S | why=W`` -> dict."""
    item: dict[str, str] = {}
    for part in text.split("|"):
        k, sep, v = part.partition("=")
        if not sep:
            k, sep, v = part.partition(":")
        if sep and k.strip():
            item[k.strip().lower()] = v.strip()
    return item


def _reply_item(text: str) -> dict[str, str] | None:
    """``uid=1 | from=A | subject=S | why=W`` -> dict (None without a uid)."""
    item = _fields(text)
    return item if item.get("uid") else None


def _important_item(text: str) -> dict[str, str] | None:
    """``from=A | subject=S | why=W`` -> dict; free text becomes the subject."""
    item = _fields(text)
    if not (item.get("from") or item.get("subject")):
        item = {"subject": text.strip()} if text.strip() else {}
    return item or None


def _draft(raw: object) -> dict[str, str] | None:
    if not isinstance(raw, dict):
        return None
    d = {k: str(raw.get(k, "")).strip() for k in _DRAFT_KEYS if raw.get(k)}
    first, _, rest = str(raw.get("body", "")).partition("\n")
    if body := (first.strip() + "\n" + textwrap.dedent(rest)).strip():
        d["body"] = body
    if d.get("uid", "").lower() in _NONE | {"unknown", "?"}:
        d.pop("uid", None)
    return d if d.get("subject") or d.get("body") else None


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
        status=status if status in STATUSES else STATUS_ALIASES.get(status, "partial"),
        headline=str(f.get("headline", "")).strip()[:300] or details.split("\n", 1)[0][:200],
        counts={} if counts_raw.lower() in _NONE else _counts(counts_raw),
        actions=list(f.get("actions", []))[:30],  # type: ignore[arg-type]
        needs_user=list(f.get("needs_user", [])),  # type: ignore[arg-type]
        next=list(f.get("next", [])),  # type: ignore[arg-type]
        needs_reply=[i for x in f.get("needs_reply", []) if (i := _reply_item(x))][:3],  # type: ignore[attr-defined]
        important=[i for x in f.get("important", []) if (i := _important_item(x))][:5],  # type: ignore[attr-defined]
        draft=_draft(f.get("draft")),
        items=[i for x in f.get("items", []) if (i := _fields(x))][:MAX_ITEMS],  # type: ignore[attr-defined]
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
    if r.needs_reply:
        lines.append("Needs a reply:")
        lines += [f"- {reply_label(i)}: {i.get('why', '')}".rstrip(": ") for i in r.needs_reply]
    if r.draft:
        lines.append(f"Draft saved: {r.draft.get('subject', '')}")
    return "\n".join(lines)


def reply_label(item: dict[str, str]) -> str:
    return " – ".join(x for x in (item.get("from", ""), item.get("subject", "")) if x) or item["uid"]


def draft_preview(d: dict[str, str], limit: int = PREVIEW_CHARS) -> str:
    """Draft card text: To/Subject + body (cut to `limit`; the full report is behind Details)."""
    body = d.get("body", "").strip()
    if len(body) > limit:
        body = body[: limit - 1].rstrip() + "…"
    head = [f"✉️ Draft saved — To: {d.get('to', '?')} · Subject: {d.get('subject', '?')}"]
    return "\n".join([*head, body] if body else head)


def relay_note(job_id: str, agent: str, r: Report) -> str:
    """Compact system note for Jarvis (no full report: it is behind the Details button)."""
    parts = [f"[task {job_id} · {agent} finished] status: {r.status}", f"headline: {r.headline}"]
    if r.counts:
        parts.append(f"counts: {counts_text(r)}")
    if r.needs_user:
        parts.append("needs_user: " + "; ".join(r.needs_user))
    if r.draft:
        parts.append(f"draft saved: {r.draft.get('subject', '')} (preview with buttons is shown separately)")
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
    for key in ("actions", "needs_user", "next"):
        items = getattr(r, key)
        if items:
            lines.append(f"{key}:")
            lines += [f"- {i}" for i in items]
    if r.needs_reply:
        lines.append("needs_reply:")
        lines += [f"- uid {i['uid']}: {reply_label(i)} ({i.get('why', '')})" for i in r.needs_reply]
    if r.draft:
        lines.append("draft: " + ", ".join(f"{k}={v}" for k, v in r.draft.items() if k != "body"))
        lines.append(r.draft.get("body", ""))
    return "\n".join(lines)


OPEN_REPORT = "Open full report"


def result_card(job_id: str, agent: str, r: Report, body: str = "", url: str = "") -> Card:
    """Task result card: headline as title, `body` (e.g. the relay reply) under it, counts as a line,
    open questions; accent by status (done = ok, partial or open questions = attention, failed = error).
    `url`: link button to the full report (dashboard page)."""
    accent: CardAccent = (
        "error" if r.status == "failed" else "attention" if r.status == "partial" or r.needs_user else "ok"
    )
    lines = [counts_text(r)] if r.counts else []
    sections = [CardSection("Result", lines)] if lines else []
    if r.needs_user:
        sections.append(CardSection("Needs you", [f"• {q}" for q in r.needs_user]))
    title = r.headline or (r.details.split("\n", 1)[0][:200] if r.details else "Task finished")
    return Card(
        title=title,
        subtitle=body,
        accent=accent,
        sections=sections,
        buttons=[CardButton(OPEN_REPORT, url=url)] if url else [],
        footer=f"{agent} · {job_id} · {r.status}",
    )


# ---- tiered report cards: quiet line or full card ------------------------------------------

DEFAULT_ICONS = (("mail", "📬"), ("job", "💼"), ("debug", "🐞"))
DEFAULT_ICON = "🤖"
TITLE_MAX = 60
QUIET_MAX = 80
MAX_STATS = 6
_CLAUSE = re.compile(r"(?<=[.;:!?])\s+|\s+[—–]\s+|\s+-\s+")
CHIP_DONE, CHIP_NEEDS, CHIP_FAILED = "done", "needs you", "failed"


def agent_icon(name: str, icon: str = "") -> str:
    """The configured icon, else one by name (mail 📬, job 💼, debug 🐞), else 🤖."""
    if icon:
        return icon
    low = name.lower()
    return next((i for key, i in DEFAULT_ICONS if key in low), DEFAULT_ICON)


def agent_label(name: str, label: str = "") -> str:
    return label or name.replace("_", " ").replace("-", " ").strip().capitalize() or "Agent"


def duration_text(seconds: float) -> str:
    s = max(0, int(seconds))
    if s < 60:
        return f"{s} s"
    if s < 3600:
        return f"{s // 60} min"
    return f"{s // 3600} h {s % 3600 // 60} min"


def short_title(text: str, n: int = TITLE_MAX) -> str:
    """First line; if too long its first clause; still too long: cut at a word with "…"."""
    line = next((ln.strip(" #*") for ln in (text or "").splitlines() if ln.strip(" #*")), "")
    line = " ".join(line.split())
    if len(line) > n:
        line = _CLAUSE.split(line, 1)[0].strip()
    if len(line) > n:
        cut = line[: n - 1].rsplit(" ", 1)[0] if " " in line[: n - 1] else line[: n - 1]
        line = cut.rstrip(" ,;:—–-") + "…"
    line = line.rstrip(" ;:,")
    return line[:-1] if line.endswith(".") and not line.endswith("..") else line


def report_title(r: Report, n: int = TITLE_MAX) -> str:
    return short_title(r.headline or r.details, n) or "Task finished"


def _num(v: str) -> float | None:
    try:
        return float(str(v).strip().replace(",", "."))
    except ValueError:
        return None


def label_for(key: str, labels: dict[str, str] | None = None) -> str:
    return (labels or {}).get(key) or key.replace("_", " ")


def report_stats(
    r: Report, keys: list[str] | None = None, labels: dict[str, str] | None = None
) -> list[CardStat]:
    """Count tiles: `keys` first (those present), then the other counts; none when all are zero."""
    order = [k for k in keys or [] if k in r.counts] + [k for k in r.counts if k not in (keys or [])]
    stats = [CardStat(label_for(k, labels), r.counts[k]) for k in order if r.counts[k] != ""]
    if all(_num(s.value) == 0 for s in stats):
        return []
    return stats[:MAX_STATS]


def is_quiet(r: Report, decisions: bool = False) -> bool:
    """A routine result: structured, status done, nothing for the user (questions, replies, important
    mail, drafts, item decisions or result buttons — `decisions`)."""
    return (
        r.structured
        and r.status == "done"
        and not (r.needs_user or r.needs_reply or r.important or r.draft or decisions)
    )


def quiet_card(icon: str, r: Report, url: str = "") -> Card:
    """One muted line, e.g. "📬 1 LinkedIn mail → Netzwerke"; tapping it opens the full report."""
    return Card(title=f"{icon} {report_title(r, QUIET_MAX)}", accent="ok", kind="quiet", url=url)


def fallback_body(r: Report, limit: int = 600) -> str:
    """The card's paragraph when Jarvis does not write it: what the agent did, or its free text."""
    text = " ".join(a.rstrip(".") + "." for a in r.actions) if r.structured else r.details
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def needs_rows(r: Report) -> list[CardRow]:
    """Open questions and mails needing a reply as rows (answered by replying to the card)."""
    rows = [CardRow(q, "reply to this card to answer") for q in r.needs_user]
    rows += [CardRow(reply_label(i), i.get("why", "") or "needs a reply") for i in r.needs_reply]
    return rows


def items_footer(r: Report, shown: int) -> str:
    """``+N more · M checked, K known`` under decision rows (counts keys ``found``/``checked``, ``known``)."""
    if not shown:
        return ""
    parts = []
    if (more := len(r.items) - shown) > 0:
        parts.append(f"+{more} more")
    seen = [f"{r.counts[k]} {w}" for k, w in (("found", "checked"), ("known", "known")) if r.counts.get(k)]
    if seen:
        parts.append(", ".join(seen))
    return " · ".join(parts)


def report_card(
    header: str,
    r: Report,
    rows: list[CardRow] | None = None,
    stats: list[CardStat] | None = None,
    body: str = "",
    url: str = "",
) -> Card:
    """Full task card: header (icon · agent · duration), status chip, short title, one prose paragraph
    (`body`; the relay puts Jarvis' reply there), stats tiles, decision rows, "Full report" link."""
    rows = list(rows or [])
    failed = r.status == "failed"
    chip = CHIP_FAILED if failed else CHIP_NEEDS if rows or r.status == "partial" else CHIP_DONE
    return Card(
        title=report_title(r),
        subtitle=body,
        accent="error" if failed else "attention",
        buttons=[CardButton(OPEN_REPORT, url=url)] if url else [],
        kind="report",
        header=header,
        chip=chip,
        stats=list(stats or []),
        rows=rows,
        url=url,
    )
