"""Set the Discord bot's avatar to the app logo (reads DISCORD_TOKEN from .env).

Usage: uv run python scripts/set_discord_avatar.py
Discord rate-limits avatar changes; run it only when the logo changes.
"""

from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

import discord
from dotenv import load_dotenv

ICON = (
    Path(__file__).resolve().parents[1]
    / "src/personal_claude_assistant/dashboard/static/icons/icon-512-maskable.png"
)


def avatar_png() -> bytes:
    return ICON.read_bytes()  # reaches every edge; Discord crops it round


async def main() -> int:
    load_dotenv()
    token = os.environ.get("DISCORD_TOKEN")
    if not token:
        print("DISCORD_TOKEN missing (put it in .env).", file=sys.stderr)
        return 1
    client = discord.Client(intents=discord.Intents.none())
    try:
        await client.login(token)
        assert client.user is not None
        await client.user.edit(avatar=avatar_png())
        print("Avatar updated.")
    finally:
        await client.close()
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
