"""``jarvis-claude``: run the Claude Code CLI the Agent SDK uses (bundled in the SDK wheel, else ``claude``
on PATH) with the given arguments, e.g. ``uv run jarvis-claude auth login`` / ``auth status``."""

from __future__ import annotations

import os
import subprocess
import sys


def main(argv: list[str] | None = None) -> None:
    from ..doctor.checks import find_claude_cli

    args = sys.argv[1:] if argv is None else argv
    cli = find_claude_cli()
    if cli is None:
        sys.exit("Claude Code CLI not found: run `uv sync` (it ships inside claude-agent-sdk)")
    if sys.platform == "win32":  # no real exec on Windows
        sys.exit(subprocess.call([cli, *args]))
    os.execv(cli, [cli, *args])
