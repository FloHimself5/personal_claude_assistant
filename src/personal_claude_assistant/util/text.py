"""Small text helpers shared by features."""

from __future__ import annotations


def short(text: object, n: int) -> str:
    """`text` on one line (runs of whitespace become one space), at most `n` characters, "…" when cut."""
    text = " ".join(str(text).split())
    return text if len(text) <= n else text[: n - 1] + "…"
