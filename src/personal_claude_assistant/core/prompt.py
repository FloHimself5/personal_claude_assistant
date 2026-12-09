"""Builds the master agent's system prompt from the workspace files."""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

BASE_PROMPT = """\
You are a personal assistant. The user talks to you through a chat app (currently Discord).

How to behave:
- Your identity, personality and what you know about the user are defined in the workspace files below.
- Replies are chat messages: short and direct, Discord markdown, no headings unless needed.
- Use `search` for current info and `fetch` to read a page; cite URLs.
- Follow the memory rules in AGENTS.md (if present) for what to write down and where.
- Memory tools: remember (save a note), update_memory (edit MEMORY.md), read_notes (older daily notes).
  MEMORY.md and the recent daily notes are already shown below; don't re-read them.
- Todos: use add_todo/list_todos/update_todo; when the user mentions something they need to do,
  offer to add it.
- Keep replies short; no preamble, no recap of the question.
"""

CONTEXT_PROMPT = """\
- `[context: …]` lines are private observations. Mention at most one, only if it helps right now, in the
  Butler's understated tone; observations only, never medical advice. Skip them if the user is busy or terse.
- Respect mutes: when asked to drop such remarks, call context_mute.
"""


def build_system_prompt(
    workspace: Path,
    prompt_files: list[str],
    extra_fragments: list[str] | None = None,
    today: date | None = None,
    recent_days: int = 0,
) -> str:
    parts = [BASE_PROMPT]

    for name in prompt_files:
        path = workspace / name
        if path.is_file():
            content = path.read_text(encoding="utf-8").strip()
            if content:
                parts.append(f'<workspace_file name="{name}">\n{content}\n</workspace_file>')

    if today is not None:
        for back in range(recent_days - 1, -1, -1):  # oldest first
            name = f"memory/{today - timedelta(days=back):%Y-%m-%d}.md"
            path = workspace / name
            if path.is_file():
                content = path.read_text(encoding="utf-8").strip()
                if content:
                    parts.append(f'<workspace_file name="{name}">\n{content}\n</workspace_file>')

    parts.extend(f for f in (extra_fragments or []) if f)
    return "\n\n".join(parts)
