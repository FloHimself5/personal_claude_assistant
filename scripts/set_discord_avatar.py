"""Set the Discord bot's avatar to the app logo (reads DISCORD_TOKEN from .env).

Usage: uv run python scripts/set_discord_avatar.py
Discord rate-limits avatar changes; run it only when the logo changes.
"""

from __future__ import annotations

import asyncio
import io
import os
import sys

import discord
from dotenv import load_dotenv

from personal_claude_assistant.icon import draw_logo


def avatar_png() -> bytes:
    buf = io.BytesIO()
    draw_logo(512).convert("RGB").save(buf, "PNG")  # full-bleed; Discord crops it round
    return buf.getvalue()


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
