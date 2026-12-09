"""Builds the master agent's system prompt from the workspace files."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

BASE_PROMPT = """\
You are a personal assistant. The user talks to you through a chat app (currently Discord).

How to behave:
- Your identity, personality and what you know about the user are defined in the workspace files below.
- Replies are chat messages: short and direct, Discord markdown, no headings unless needed.
- Use web search / fetch when you need current or external information, and say where facts came from.
- Your working directory is your workspace. You may read and edit files only inside it.
- Follow the memory rules in AGENTS.md (if present) for what to write down and where.
"""


def build_system_prompt(
    workspace: Path,
    prompt_files: list[str],
    extra_fragments: list[str] | None = None,
    now: datetime | None = None,
) -> str:
    now = now or datetime.now().astimezone()
    parts = [BASE_PROMPT, f"Current local time: {now:%A, %Y-%m-%d %H:%M %Z}"]

    for name in prompt_files:
        path = workspace / name
        if path.is_file():
            content = path.read_text(encoding="utf-8").strip()
            if content:
                parts.append(f'<workspace_file name="{name}">\n{content}\n</workspace_file>')

    parts.extend(f for f in (extra_fragments or []) if f)
    return "\n\n".join(parts)
