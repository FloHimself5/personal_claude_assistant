"""Compact list cards (chat): rows under small headings, the first few shown, the rest behind "show all"."""

from __future__ import annotations

from .interfaces import LIST_COLLAPSED_AFTER, Card, CardRow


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
