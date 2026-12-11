# ruff: noqa: E501
"""One-time, READ-ONLY snapshot of a Tricount via its share link (E41).

Run by hand, never scheduled; NOT a project dependency:

    uv run --with tricount-api==0.1.2 python scripts/tricount_snapshot.py <share-link-or-token> --out private/imports/

WARNING: this uses the UNOFFICIAL, reverse-engineered Tricount (bunq) API through the
third-party `tricount-api` package (verified against 0.1.2). It may break at any time and
is a terms-of-service grey area, so use it once per tricount and then stop. The script only
issues GET requests for the tricount and its receipt images (plus the anonymous device
registration the API requires); it never calls join/create/edit/delete. The share link
grants access to the tricount: it is kept out of the output file and out of the log.

Output (git-ignored dir): tricount-<id>.json (raw API response + `_snapshot` metadata) and
tricount-<id>-attachments/<entry-uuid>-<n>.<ext>.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import tempfile
from collections import Counter
from pathlib import Path

WARNING = (
    "WARNING: unofficial, reverse-engineered Tricount API (tricount-api 0.1.2). Read-only, one-time use.\n"
    "         It can break any time and is a ToS grey area. Do not schedule or sync with it."
)


def extract_token(link: str) -> str:
    """Share link (https://tricount.com/tXXXX or /<lang>/tXXXX) or bare token -> token."""
    m = re.search(r"(t[A-Za-z0-9]{6,})\s*/?$", link.strip().split("?")[0])
    if not m:
        raise SystemExit("Could not find a tricount token (looks like tAbCdEf...) in the argument.")
    return m.group(1)


def find_urls(obj: object) -> list[tuple[str, str]]:
    """All (type, url) pairs in an attachment structure (shape not fully documented)."""
    found: list[tuple[str, str]] = []
    if isinstance(obj, dict):
        url = obj.get("url")
        if isinstance(url, str) and url.startswith("http"):
            found.append((str(obj.get("type", "")), url))
        for v in obj.values():
            found += find_urls(v)
    elif isinstance(obj, list):
        for v in obj:
            found += find_urls(v)
    return found


def best_url(att: object) -> str | None:
    urls = find_urls(att)
    for kind, url in urls:
        if kind.upper() == "ORIGINAL":
            return url
    return urls[0][1] if urls else None


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("link", help="share link or token")
    ap.add_argument("--out", default="private/imports", help="output directory (must be git-ignored)")
    args = ap.parse_args()
    print(WARNING, file=sys.stderr)
    token = extract_token(args.link)

    try:
        from tricount import Credentials, TricountAPI  # type: ignore[import-not-found]
    except ImportError as exc:
        raise SystemExit(
            "Run via: uv run --with tricount-api==0.1.2 python scripts/tricount_snapshot.py ..."
        ) from exc

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    # Device credentials live in a temp dir and are deleted afterwards.
    with tempfile.TemporaryDirectory() as tmp:
        cred_file = Path(tmp) / "tricount_credentials.json"
        creds = Credentials.generate()
        creds.save(cred_file)
        try:
            client = TricountAPI(creds)
            client.authenticate()
            # Same GET as TricountAPI.get_tricount(), but keep the raw JSON (the typed model drops
            # amount_local, exchange_rate and attachments).
            resp = client.session.get(
                f"https://api.tricount.bunq.com/v1/user/{client.user_id}/registry",
                params={"public_identifier_token": token},
            )
            resp.raise_for_status()
            registry = next((i["Registry"] for i in resp.json()["Response"] if "Registry" in i), None)
            if registry is None:
                raise SystemExit("No tricount found for that link.")
            registry.pop("public_identifier_token", None)  # the token is a write-capable secret

            files: dict[str, list[str]] = {}
            att_dir = out / f"tricount-{registry.get('id', 'x')}-attachments"
            for item in registry.get("all_registry_entry", []):
                e = item.get("RegistryEntry")
                if not e:
                    continue
                for n, att in enumerate(e.get("attachment") or []):
                    url = best_url(att)
                    if not url:
                        continue
                    r = client.session.get(url)
                    if r.status_code != 200:
                        print(f"  attachment skipped ({r.status_code})", file=sys.stderr)
                        continue
                    ctype = r.headers.get("content-type", "image/jpeg").split(";")[0]
                    ext = {"image/png": ".png", "application/pdf": ".pdf"}.get(ctype, ".jpg")
                    att_dir.mkdir(parents=True, exist_ok=True)
                    name = f"{e.get('uuid', e.get('id'))}-{n}{ext}"
                    (att_dir / name).write_bytes(r.content)
                    files.setdefault(str(e.get("uuid")), []).append(f"{att_dir.name}/{name}")
            registry["_snapshot"] = {"tool": "tricount-api 0.1.2", "attachments": files}
            target = out / f"tricount-{registry.get('id', 'x')}.json"
            target.write_text(json.dumps(registry, indent=2, ensure_ascii=False), encoding="utf-8")
        finally:
            cred_file.unlink(missing_ok=True)  # device credentials: throw away

    entries = [i["RegistryEntry"] for i in registry.get("all_registry_entry", []) if "RegistryEntry" in i]
    members = [m for x in registry.get("memberships", []) for m in x.values()]
    cur = Counter((e.get("amount_local") or e.get("amount") or {}).get("currency", "?") for e in entries)
    print(f"Saved {target}")
    print(f"Title: {registry.get('title')} | group currency: {registry.get('currency')}")
    print(
        f"Members ({len(members)}): "
        + ", ".join((m.get("alias") or {}).get("display_name", "?") for m in members)
    )
    print(
        f"Entries: {len(entries)} | currencies: {dict(cur)} | receipts downloaded: {sum(map(len, files.values()))}"
    )
    bal = {k: v for k, v in registry.items() if "balance" in k.lower() or "settle" in k.lower()}
    print(
        f"App balances in response: {json.dumps(bal)[:400] if bal else 'none (read them off the app and pass --expect)'}"
    )
    print(
        "Credential file deleted. Next: python -m personal_claude_assistant.expenses.importers <file> --group ... --dry-run"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
