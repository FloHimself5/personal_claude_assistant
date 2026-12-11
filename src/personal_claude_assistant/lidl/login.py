"""`uv run lidl-login`: fallback one-time Lidl Plus login on the server (the app's Connections → Lidl is the
main path). Opens the Lidl login in a browser; you paste the `com.lidlplus.app://callback?code=...` URL
back. The refresh token goes to the keyring (else a 0600 file) and is never printed."""

from __future__ import annotations

import asyncio
import sys
import time
import webbrowser

STEPS = """Lidl Plus login (unofficial API; it may break and is likely against Lidl's terms, see docs/lidl.md)
1. A browser opens the Lidl login (else open the URL below). Open the developer tools first
   (Network tab, "Preserve log" on).
2. Log in. The last request goes to com.lidlplus.app://callback?code=... (the browser cannot open it).
3. Copy that full URL and paste it here within 10 minutes.
"""


def main(argv: list[str] | None = None) -> int:
    from ..config import load_settings
    from .client import LidlClient, code_from, login_url, pkce
    from .parse import LidlError
    from .store import LidlStore
    from .token import save_token

    settings = load_settings()
    cfg, data_dir = settings.lidl, settings.data_dir
    verifier, challenge = pkce()
    url = login_url(challenge, cfg.country, cfg.language)
    print(STEPS)
    print(url, "\n")
    webbrowser.open(url)
    try:
        code = code_from(input("Callback URL: "))
    except (ValueError, EOFError, KeyboardInterrupt) as e:
        print(f"Stopped: {e or 'no input'}")
        return 1
    where: list[str] = []

    def keep(token: str) -> None:
        where.append(save_token(data_dir, token))

    async def go() -> str | None:
        client = LidlClient(cfg.country, cfg.language, cfg.app_version, None, keep)
        try:
            await client.exchange_code(code, verifier)
        finally:
            await client.aclose()
        fp.append(client.fingerprint or "")
        return client.account

    fp: list[str] = []
    try:
        account = asyncio.run(go())
    except LidlError as e:
        print(f"Login failed: {e}")
        return 1
    store = LidlStore(data_dir / "lidl.db")
    store.set_meta("account", account)
    store.set_meta("account_fp", (fp or [""])[-1] or None)
    store.set_meta("connected_at", str(time.time()))
    store.set_meta("last_error", None)
    store.set_meta("failure_posted", None)
    store.close()
    who = f" ({account})" if account else ""
    print(f"Lidl connected{who}; login saved to the {where[-1] if where else 'keyring'}.")
    if not cfg.enabled:
        print("Turn it on with `lidl: {enabled: true}` in config.yaml and restart.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
