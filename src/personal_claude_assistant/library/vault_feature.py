"""Vault feature: the phone API for end-to-end encrypted files (`/api/v1/vault`, docs/app-api.md).

Ciphertext in, ciphertext out: this side never decrypts (it has no key and no decryption code)."""

from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response

from ..config import LibraryConfig
from ..core.feature import ApiDeps, Feature, FeatureContext
from .vault import VaultError, VaultStore

NO_STORE = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}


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
            "You see only the names (library listings mark them with 🔒) and can never open, read, "
            "summarise or send them. To add a file the user attaches it in the app chat and writes e.g. "
            "'in den Tresor' / 'put this in the vault' (the app encrypts it before upload), picks "
            "'🔒 To vault' in the attach menu, or shares it to 'Jarvis Vault'. To view: app → Library → "
            "Vault (passphrase or fingerprint), or the read-only /vault page on the Mac. Files sent as "
            "normal chat messages are not secret: if the user sends something that looks secret the normal "
            "way, suggest the vault next time."
        )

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
