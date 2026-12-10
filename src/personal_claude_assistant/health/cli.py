"""`uv run zepp-check`: log in with ZEPP_EMAIL / ZEPP_PASSWORD and print the last 3 days."""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys
from datetime import date, timedelta

from dotenv import load_dotenv


async def check(client, days: int = 3) -> int:
    from .format import compact

    try:
        tok = await client.login()
        print(f"logged in · data host {tok.host}")
        end = date.today()
        rows = await client.fetch(end - timedelta(days=days - 1), end)
    except Exception as e:  # show the reason, never the credentials
        print(f"zepp-check failed: {type(e).__name__}: {e}")
        return 1
    print(compact(rows, client.tz))
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(description="Check the Zepp login and print recent summaries")
    parser.add_argument("--config", default="config.yaml")
    parser.add_argument("--days", type=int, default=3)
    parser.add_argument("-v", "--verbose", action="store_true")
    args = parser.parse_args()
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.WARNING)
    logging.getLogger("httpx").setLevel(logging.WARNING)  # request URLs can carry the user id

    from ..config import Settings, load_settings
    from ..instances.home import base_dir
    from . import make_zepp_client

    cfg = base_dir() / args.config  # JARVIS_HOME, else the working directory (absolute paths win)
    if cfg.exists():
        settings = load_settings(cfg)
    else:
        load_dotenv(base_dir() / ".env")
        settings = Settings()
    tz = None
    if settings.routines.timezone:
        from zoneinfo import ZoneInfo

        tz = ZoneInfo(settings.routines.timezone)
    client = make_zepp_client(settings, tz)
    if client is None:
        print("Set ZEPP_EMAIL and ZEPP_PASSWORD in .env (Zepp email/password account).")
        sys.exit(2)
    sys.exit(asyncio.run(check(client, max(1, min(args.days, 30)))))


if __name__ == "__main__":
    main()
