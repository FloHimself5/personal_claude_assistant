"""Helpers for fitting long replies into chat-message limits."""

from __future__ import annotations


def split_message(text: str, limit: int = 2000) -> list[str]:
    """Split text into chunks ≤ limit, preferring paragraph/line/word breaks and keeping
    ``` code fences balanced across chunks."""
    text = text.strip()
    if not text:
        return []

    chunks: list[str] = []
    fence_open: str | None = None  # the opening fence line (e.g. "```python") carried into next chunk

    while text:
        prefix = f"{fence_open}\n" if fence_open else ""
        budget = limit - len(prefix) - 4  # room for a closing "\n```"
        if len(prefix) + len(text) <= limit:
            chunks.append(prefix + text)
            break

        cut = _find_cut(text, budget)
        piece, text = text[:cut].rstrip(), text[cut:].lstrip("\n")

        fence_open = _fence_state(piece, fence_open)
        chunk = prefix + piece
        if fence_open:
            chunk += "\n```"
        chunks.append(chunk)

    return chunks


def _find_cut(text: str, budget: int) -> int:
    window = text[:budget]
    for sep in ("\n\n", "\n", " "):
        idx = window.rfind(sep)
        if idx > budget // 2:
            return idx + len(sep)
    return budget


def _fence_state(piece: str, fence_open: str | None) -> str | None:
    """Return the open fence line after `piece`, or None if no fence is open."""
    for line in piece.splitlines():
        stripped = line.strip()
        if stripped.startswith("```"):
            fence_open = None if fence_open else stripped
    return fence_open
