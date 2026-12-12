"""`/lidl` (admin): status | sync | review | map <receipt name> = <product> | ignore <receipt name> |
pending | login. No model call."""

from __future__ import annotations

from typing import Any

from ..core.interfaces import CommandHandler, IncomingMessage

HELP = (
    "/lidl status · /lidl sync · /lidl review · /lidl map <receipt name> = <product> · "
    "/lidl mapall (map names with exactly one strong suggestion; asks to confirm) · "
    "/lidl ignore <receipt name> · /lidl reprocess (re-match the review list) · "
    "/lidl pending (re-post unanswered expense cards) · /lidl login"
)
LOGIN = (
    "Connect Lidl in the app (Connections → Lidl). Fallback on the server: `uv run lidl-login`. "
    "Unofficial API: it may break; see docs/lidl.md."
)


def feature_products(sync: Any) -> list[Any]:
    kstore = getattr(sync.kitchen, "store", None)
    return kstore.products() if kstore is not None else []


def lidl_command(feature: Any) -> CommandHandler:
    async def handler(msg: IncomingMessage, args: str) -> str:
        from .token import load_token

        sync = feature.sync
        verb, _, rest = args.strip().partition(" ")
        verb, rest = verb.lower(), rest.strip()
        if verb in ("", "status"):
            ok, detail = sync.health(load_token(feature.data_dir) is not None)
            review = len(sync.store.review())
            head = f"Lidl sync: {'ok' if ok else 'not ok'} ({detail})"
            return f"{head}; {sync.store.count()} receipts, {review} to review."
        if verb == "sync":
            if feature.sync_lock.locked():
                return "A Lidl sync is already running."
            async with feature.sync_lock:
                return await sync.run_once()
        if verb == "review":
            lines = sync.store.review()
            if not lines:
                return "Nothing to review."
            rows = []
            for g in sync.review_items():
                hint = f" (maybe: {', '.join(g['suggestions'])})" if g["suggestions"] else ""
                rows.append(f"• {g['name']}{hint}")
            return "Unknown receipt items (map them with /lidl map <name> = <product>):\n" + "\n".join(rows)
        if verb == "map":
            name, sep, product = rest.partition("=")
            if not sep or not name.strip() or not product.strip():
                return "Usage: /lidl map <receipt name> = <product>"
            known = {p.name.casefold() for p in feature_products(sync)}
            new = product.strip().casefold() not in known
            n = await sync.map_item(name.strip(), product.strip(), new=new)
            return f"Learned: {name.strip()} → {product.strip()} ({n} line(s) put into stock)."
        if verb == "mapall":
            pairs = sync.bulk_candidates()
            if not pairs:
                return "No review item has exactly one strong suggestion."
            if rest.lower() != "confirm":
                rows = "\n".join(f"• {p['name']} → {p['product']}" for p in pairs)
                return f"Map {len(pairs)} item(s)?\n{rows}\nConfirm with /lidl mapall confirm."
            done = await sync.map_all_suggested()
            return f"Mapped {len(done)} item(s); {len(sync.store.review_groups())} left to review."
        if verb == "ignore":
            if not rest:
                return "Usage: /lidl ignore <receipt name>"
            n = await sync.map_item(rest, "")
            return f"Ignoring {rest} from now on ({n} line(s) dropped from review)."
        if verb == "reprocess":
            r = await sync.reprocess_review()
            return (
                f"Reprocessed: {r['stocked']} put into stock, {r['ignored']} ignored, "
                f"{r['still_review']} still to review."
            )
        if verb == "pending":
            sync.repost()
            n = await sync.propose_pending()
            return f"{n} expense card(s) posted." if n else "No expense cards to post (or quiet hours)."
        if verb == "login":
            return LOGIN
        return HELP

    return handler
