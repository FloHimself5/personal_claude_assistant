"""Vault feature: the phone API for end-to-end encrypted files (`/api/v1/vault`, docs/app-api.md).

Ciphertext in, ciphertext out: this side never decrypts (it has no key and no decryption code)."""

from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response

from ..config import LibraryConfig
from ..core.feature import ApiDeps, Feature, FeatureContext, McpServer
from ..core.interfaces import CommandHandler, IncomingMessage
from .vault import HIDDEN_NAME, MARK, VaultError, VaultItem, VaultStore

NO_STORE = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}

HOW_TO_ADD = (
    "To add: attach a file in the app chat and write 'in den Tresor' / 'put this in the vault', pick "
    "'🔒 To vault' in the attach menu, or share it to 'Jarvis Vault'."
)
HOW_TO_OPEN = "To open: app → Tools → 🔒 Vault (passphrase or fingerprint)."
NOT_SET_UP = (
    "The vault isn't set up yet. Open it in the app (Tools → 🔒 Vault) and choose a passphrase; "
    "files are encrypted on the phone before upload."
)
MAX_LISTED = 50


def human_size(n: int) -> str:
    if n < 1024:
        return f"{n} B"
    if n < 1 << 20:
        return f"{n // 1024} KB"
    return f"{n / 1048576:.1f} MB"


def _item_line(i: VaultItem) -> str:
    """Name (or "Hidden item"), size, date: never content, ids or ciphertext."""
    name = HIDDEN_NAME if i.hidden else i.name
    return f"{MARK} {name} · {human_size(i.size)} · {i.created_at[:10]}"


def _plural(n: int) -> str:
    return f"{n} item{'' if n == 1 else 's'}"


def vault_list_text(store: VaultStore, query: str = "") -> str:
    """What the `vault_list` tool returns: names, sizes, dates and a count."""
    if store.config() is None:
        return NOT_SET_UP
    q = query.strip()
    every = store.list()
    items = store.find(q, len(every) or 1) if q else every
    if not items:
        return f"No vault item matches '{q}'." if q else f"The vault is set up but empty. {HOW_TO_ADD}"
    head = f"Vault: {_plural(len(every))}" + (f", {len(items)} matching '{q}'" if q else "")
    lines = [f"{head} (names only; the contents are encrypted and only the user can open them in the app):"]
    lines += [_item_line(i) for i in items[:MAX_LISTED]]
    if len(items) > MAX_LISTED:
        lines.append(f"… and {len(items) - MAX_LISTED} more")
    return "\n".join(lines)


def vault_status_text(store: VaultStore) -> str:
    """The `/vault` command: set up or not, item count, how to add / open."""
    if store.config() is None:
        return f"🔒 {NOT_SET_UP}\n{HOW_TO_ADD}"
    n = len(store.list())
    return f"🔒 Vault: set up, {_plural(n)} (end-to-end encrypted).\n{HOW_TO_ADD}\n{HOW_TO_OPEN}"


class VaultFeature(Feature):
    name = "vault"
    config_model = LibraryConfig
    config_section = "library"
    app_capability = "vault"

    def __init__(self) -> None:
        self.store: VaultStore | None = None

    def enabled(self, cfg: LibraryConfig) -> bool:
        return bool(cfg.enabled and cfg.vault)

    def build(self, ctx: FeatureContext, cfg: LibraryConfig) -> Any | None:
        lib = ctx.get("library")
        self.store = getattr(lib, "vault", None)
        return self.store

    def prompt(self) -> str | None:
        return (
            "Vault: the user has an end-to-end encrypted vault for secret files (recovery codes, keys). "
            "You see only the names: `vault_list` lists them (name, size, date; it says when the vault isn't "
            "set up yet) and library listings mark them with 🔒. You can never open, read, summarise or send "
            "them. To add a file the user attaches it in the app chat and writes e.g. "
            "'in den Tresor' / 'put this in the vault' (the app encrypts it before upload), picks "
            "'🔒 To vault' in the attach menu, or shares it to 'Jarvis Vault'. To view: app → Tools → "
            "🔒 Vault (passphrase or fingerprint), or the read-only /vault page on the Mac; the `/vault` "
            "command shows the status. Files sent as normal chat messages are not secret: if the user sends "
            "something that looks secret the normal way, suggest the vault next time."
        )

    def mcp_servers(self) -> dict[str, McpServer]:
        from claude_agent_sdk import create_sdk_mcp_server, tool

        store = self.store
        if store is None:
            return {}

        @tool(
            "vault_list",
            "List the user's encrypted vault (🔒): item names, sizes, dates and the count; hidden names show "
            "as 'Hidden item'. Never the contents (nobody but the user can open them). Optional query "
            "filters by name. Use it for 'what's in my vault?', 'was liegt im Tresor?'.",
            {"type": "object", "properties": {"query": {"type": "string"}}},
        )
        async def vault_list(args: dict[str, Any]) -> dict[str, Any]:
            text = vault_list_text(store, str(args.get("query") or ""))
            return {"content": [{"type": "text", "text": text}]}

        server = create_sdk_mcp_server(name="vault", tools=[vault_list])
        return {"vault": (server, ["mcp__vault__vault_list"])}

    def commands(self) -> dict[str, CommandHandler]:
        store = self.store
        if store is None:
            return {}

        async def vault(msg: IncomingMessage, arg: str) -> str:
            return vault_status_text(store)

        return {"vault": vault}

    def api_routes(self, router: APIRouter, deps: ApiDeps) -> None:
        from ..app_api.api import read_json

        Authed = Annotated[Any, Depends(deps.auth)]
        store = self.store
        assert store is not None
        cap = (store.max_bytes * 4) // 3 + 64 * 1024

        def bad(err: VaultError) -> HTTPException:
            return HTTPException(400, str(err))

        @router.get("/vault")
        async def vault_index(device: Authed) -> dict[str, Any]:
            """Config (KDF params + check value; null = not set up) and every item's metadata."""
            return {"config": store.config(), "items": [i.as_dict() for i in store.list()]}

        @router.put("/vault/config")
        async def vault_config(request: Request, device: Authed) -> dict[str, Any]:
            try:
                return {"ok": True, "config": store.set_config(await read_json(request, 16 * 1024))}
            except VaultError as err:
                raise bad(err) from None

        @router.put("/vault/items/{item_id}")
        async def vault_put(item_id: str, request: Request, device: Authed) -> dict[str, Any]:
            try:
                item, created = store.put(item_id, await read_json(request, cap))
            except VaultError as err:
                raise bad(err) from None
            return {"ok": True, "created": created, "item": item.as_dict()}

        @router.patch("/vault/items/{item_id}")
        async def vault_rename(item_id: str, request: Request, device: Authed) -> dict[str, Any]:
            try:
                item = store.rename(item_id, await read_json(request, 16 * 1024))
                return {"ok": True, "item": item.as_dict()}
            except VaultError as err:
                raise (HTTPException(404, str(err)) if store.get(item_id) is None else bad(err)) from None

        @router.get("/vault/items/{item_id}/blob")
        async def vault_blob(item_id: str, device: Authed) -> Response:
            """The ciphertext (nonce and KDF params are in the item's metadata)."""
            blob = store.blob(item_id)
            if blob is None:
                raise HTTPException(404, "no such item")
            return Response(blob, media_type="application/octet-stream", headers=NO_STORE)

        @router.delete("/vault/items/{item_id}")
        async def vault_delete(item_id: str, device: Authed) -> dict[str, Any]:
            if not store.delete(item_id):
                raise HTTPException(404, "no such item")
            return {"ok": True}
