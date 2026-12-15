"""`uv run assistant kiosk create|list|revoke`: pair a shared household display (a restricted device).

`create` prints a one-time pairing code and QR code like the phone pairing; the kiosk token itself is
only ever returned to the device that redeems the code (the server stores a hash) and never printed."""

from __future__ import annotations

import argparse
import sys

from .devices import ROLE_KIOSK, DeviceStore
from .pairing import owner_id, pair_link, pair_text


def main(argv: list[str] | None = None) -> None:
    from ..config import load_settings
    from ..util.console import tolerant_stdout
    from ..util.qr import qr_text

    tolerant_stdout()
    parser = argparse.ArgumentParser(prog="assistant kiosk", description="Household kiosk devices")
    parser.add_argument("--config", default="config.yaml")
    sub = parser.add_subparsers(dest="cmd", required=True)
    create = sub.add_parser("create", help="print a one-time pairing code for a new kiosk")
    create.add_argument("name", help="what the kiosk is called, e.g. 'Living room'")
    sub.add_parser("list", help="list paired kiosks")
    revoke = sub.add_parser("revoke", help="revoke a paired kiosk (any device name works)")
    revoke.add_argument("name")
    args = parser.parse_args(argv)
    try:
        settings = load_settings(args.config)
    except FileNotFoundError as e:
        sys.exit(str(e))
    store = DeviceStore(settings.data_dir / "app.db")
    try:
        if args.cmd == "list":
            kiosks = [d for d in store.list() if d.is_kiosk]
            print("\n".join(f"- {d.name}" for d in kiosks) or "No paired kiosks.")
        elif args.cmd == "revoke":
            print(f"Revoked {store.revoke(args.name)} device(s).")
        else:
            public_url = settings.dashboard.public_url
            code, expires = store.new_code(owner_id(settings), role=ROLE_KIOSK)
            print(f"Kiosk '{args.name}': restricted device (shopping, lights, plugs, timers, transit).")
            print("Pair the kiosk with the code below, using the name above as the device name.\n")
            print(pair_text(public_url, code, expires).replace("**", ""))
            if public_url:
                print()
                print(qr_text(pair_link(public_url, code)))
    finally:
        store.close()
