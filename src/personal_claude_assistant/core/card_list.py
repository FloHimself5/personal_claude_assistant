"""Compact list cards (chat): rows under small headings, the first few shown, the rest behind "show all"."""

from __future__ import annotations

from .interfaces import LIST_COLLAPSED_AFTER, Card, CardRow

SUMMARY_MIN_LINES = 8
"""A sectioned card with fewer lines than this stays as it is (short enough to read)."""


def summary_card(title: str, summary: str, sections: dict[str, list[str]], per_section: int = 2) -> Card:
    """Long briefing as a summary card: a one-line summary, 1-2 rows per section under its heading.

    Rows beyond ``per_section`` are appended after the first ones, so "show all" (rows past
    ``collapsed_after``) expands them."""
    head: list[CardRow] = []
    rest: list[CardRow] = []
    for name, lines in sections.items():
        for i, line in enumerate(lines):
            (head if i < per_section else rest).append(CardRow(line, group=name))
    return Card(
        title=title,
        subtitle=summary,
        kind="list",
        rows=head + rest,
        collapsed_after=max(LIST_COLLAPSED_AFTER, len(head)),
    )


def brief_summary_card(card: Card, per_section: int = 2) -> Card:
    """The app's view of a long sectioned briefing: one-line summary + a few rows per section.

    Short briefings (under ``SUMMARY_MIN_LINES`` lines) and cards without sections come back unchanged."""
    if sum(len(s.lines) for s in card.sections) < SUMMARY_MIN_LINES:
        return card
    summary = " · ".join(x.strip() for x in card.subtitle.splitlines() if x.strip())
    if len(summary) > 140:
        summary = summary[:139].rstrip() + "…"
    out = summary_card(
        card.title, summary, {s.heading: s.lines for s in card.sections if s.lines}, per_section
    )
    out.accent, out.buttons, out.footer = card.accent, card.buttons, card.footer
    return out


def shopping_card(items: list[tuple[int, str, str]], title: str = "Shopping list") -> Card | None:
    """Compact shopping list: (id, text, meta) rows, Done = tick off (``shop.done:<id>``)."""
    if not items:
        return None
    rows = [CardRow(text, meta, action=f"shop.done:{i}") for i, text, meta in items]
    return Card(title=title, kind="list", rows=rows, collapsed_after=LIST_COLLAPSED_AFTER)


def plain_list_card(title: str, rows: list[tuple[str, str]], subtitle: str = "") -> Card | None:
    """Compact list of read-only rows (mail, search results): (text, meta), no button."""
    if not rows:
        return None
    return Card(
        title=title,
        subtitle=subtitle,
        kind="list",
        rows=[CardRow(t, m) for t, m in rows],
        collapsed_after=LIST_COLLAPSED_AFTER,
    )


def mail_card(mails: list[dict[str, str]], title: str = "Mail") -> Card | None:
    """Mail list (triage ``view`` dicts): sender + subject, category/summary as meta; no buttons."""
    rows = [
        (
            f"{m.get('name') or m.get('sender', '')}: {m.get('subject', '')}".strip(": "),
            " · ".join(x for x in (m.get("category", ""), m.get("summary", "")) if x),
        )
        for m in mails
    ]
    return plain_list_card(title, rows)


def search_card(results: list[dict[str, str]], title: str = "Search results") -> Card | None:
    """Web search results: title + snippet as meta; no buttons."""
    rows = [
        (" ".join(str(r.get("title", "")).split()), " ".join(str(r.get("snippet", "")).split())[:120])
        for r in results
    ]
    return plain_list_card(title, rows)
