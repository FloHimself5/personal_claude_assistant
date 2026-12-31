"""``/api/v1/kitchen/...`` for the companion app (mounted by ``app_api.api.app_api_router``, same auth).
No `from __future__ import annotations`: FastAPI reads the (runtime) ``authed`` annotation."""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse

from ..app_api.dedupe import ClientIds
from . import images
from .off import LookupFailed
from .recipe_import import MAX_PHOTOS, DraftRecipe, apply_edits, parse_ingredient_line
from .service import KitchenService
from .stocktake import MAX_IMAGES, duplicates, for_service, tidy_duplicate
from .units import name_key

log = logging.getLogger(__name__)
STOCKTAKE_MAX_BYTES = 15 * 1024 * 1024

ReadJson = Callable[[Request, int], Awaitable[dict[str, Any]]]


def _errors(fn: Callable[[], Any]) -> Any:
    try:
        return fn()
    except LookupError as e:
        raise HTTPException(404, str(e)) from None
    except ValueError as e:
        raise HTTPException(400, str(e)) from None


def add_kitchen_routes(
    router: APIRouter, svc: KitchenService, authed: Any, read_json: ReadJson, cap: int
) -> None:
    st = svc.store
    seen = ClientIds(getattr(st, "_db", None))

    def shopping() -> dict[str, Any]:
        return {"items": [i.json() for i in st.shopping()]}

    def stock(location: str | None = None) -> dict[str, Any]:
        meta = {p.id: p for p in st.products()}  # aliases/brand/category let the app search client-side
        items = []
        for s in st.stock(location=location):
            d, p = s.json(), meta.get(s.product_id)
            d.update(
                aliases=p.aliases if p else [],
                brand=p.brand if p else None,
                category=p.category if p else None,
            )
            items.append(d)
        if location in (None, "", "storage"):  # no amount: `qty` null, `always` true, a negative id
            for p in meta.values():
                if p.always:
                    row = {"id": -p.id, "product_id": p.id, "name": p.name, "location": "storage"}
                    row |= {
                        "qty": None,
                        "unit": "",
                        "best_before": None,
                        "updated": None,
                        "added_by_instance": None,
                    }
                    row |= {"aliases": p.aliases, "brand": p.brand, "category": p.category, "always": True}
                    items.append(row)
        return {"items": items, "locations": st.locations()}

    @router.get("/kitchen/shopping")
    async def get_shopping(device: authed) -> dict[str, Any]:
        return shopping()

    @router.post("/kitchen/shopping")
    async def post_shopping(request: Request, device: authed) -> dict[str, Any]:
        """{"action": "add", "items": [{name, qty?, unit?}]} | {"action": "check", "id", location?, qty?,
        unit?, best_before?} | {"action": "remove", "id"} | {"action": "clear"} | {"action": "cancel",
        "client_id"} (takes back an add whose answer the phone never saw). An add answers with `added`: the
        ids of its rows, the same ones when it is repeated."""
        data = await read_json(request, cap)
        action = data.get("action")

        cid = data.get("client_id")

        def run() -> dict[str, Any]:
            if action == "add":
                items = data.get("items")
                if not isinstance(items, list) or not items or not all(isinstance(i, dict) for i in items):
                    raise ValueError("items must be a non-empty list of objects")
                if (known := seen.get("shopping", cid)) is not None:  # a replayed offline-queue item
                    return {"added": known.get("ids", [])}
                there = {i.id for i in st.shopping()}
                rows = [st.shopping_add(str(i.get("name") or ""), i.get("qty"), i.get("unit")) for i in items]
                ids = [r.id for r in rows]
                seen.record("shopping", cid, {"ids": ids, "new": [i for i in ids if i not in there]})
                return {"added": ids}
            elif action == "cancel":
                known = seen.get("shopping", cid) or {}
                on_list = {i.id for i in st.shopping()}
                for i in known.get("new", []):  # never a row that was on the list before
                    if i in on_list:
                        st.shopping_remove(i)
                seen.record("shopping", cid, {"ids": []})  # the add may still be on its way
            elif action == "check":
                more = (data.get(k) for k in ("location", "qty", "unit", "best_before"))
                st.shopping_check(_ref(data), *more)
            elif action == "remove":
                st.shopping_remove(_ref(data))
            elif action == "clear":
                st.shopping_clear_checked()
            else:
                raise ValueError("action must be add, check, remove, clear or cancel")
            return {}

        extra = _errors(run)
        return {"ok": True, **shopping(), **extra}

    @router.get("/kitchen/stock")
    async def get_stock(device: authed, location: str | None = None) -> dict[str, Any]:
        return _errors(lambda: stock(location))

    @router.post("/kitchen/stock")
    async def post_stock(request: Request, device: authed) -> dict[str, Any]:
        """{"action": "add"|"remove"|"set", "name", qty?, unit?, location?, best_before?, min_qty?} or
        {"action": "always", "name", "on"?: bool}: always there, without an amount (off: not known again)."""
        data = await read_json(request, cap)
        action, name = data.get("action"), str(data.get("name") or "")
        qty, unit, loc, bb = (data.get(k) for k in ("qty", "unit", "location", "best_before"))

        def run() -> None:
            if action == "add":
                st.stock_add(name, qty, unit, loc, bb, data.get("category"))
            elif action == "remove":
                st.stock_remove(name, qty, unit, loc)
            elif action == "set":
                st.stock_set(name, qty or 0, unit, loc, bb)
            elif action == "always":
                st.set_always(name, data.get("on") is not False)
            else:
                raise ValueError("action must be add, remove, set or always")
            if "min_qty" in data:
                st.set_min(name, data.get("min_qty"), unit)

        _errors(run)
        return {"ok": True, **stock()}

    @router.post("/kitchen/stock/move")
    async def post_stock_move(request: Request, device: authed) -> dict[str, Any]:
        """{"name", "to_location", from_location?, qty?, unit?}: moves stock (all of it, or qty) to another
        place, keeping unit and best_before and merging into what is there."""
        data = await read_json(request, cap)
        name = str(data.get("name") or "")
        to, frm, qty, unit = (data.get(k) for k in ("to_location", "from_location", "qty", "unit"))
        _errors(lambda: st.stock_move(name, str(to or ""), frm, qty, unit))
        return {"ok": True, **stock()}

    @router.get("/kitchen/fridge")
    async def get_fridge(device: authed, location: str = "fridge") -> dict[str, Any]:
        """{"items": [{id, product_id, product, qty, unit, best_before, days_left, expired}]}: soonest
        best-before first, undated last."""
        if st.storage_only:  # no fridge in this kitchen: the app hides the page
            raise HTTPException(404, "no fridge is kept")
        return _errors(lambda: {"items": st.eat_soon(location)})

    @router.post("/kitchen/fridge")
    async def post_fridge(request: Request, device: authed) -> dict[str, Any]:
        """{"action": "ate"|"used_up"|"thrown", "id", qty?} on one stock row (ate without qty = one
        portion: 1 pcs, 150 g, 200 ml); {"action": "undo", "done": <a previous "done">} reverses it."""
        data = await read_json(request, cap)
        action = data.get("action")

        def run() -> dict[str, Any] | None:
            if action == "undo":
                done = data.get("done")
                if not isinstance(done, dict):
                    raise ValueError("done must be an object")
                st.stock_undo(done)
                return None
            return st.stock_action(data.get("id"), str(action or ""), data.get("qty"))

        done = _errors(run)
        return {"ok": True, "done": done, "items": st.eat_soon(str(data.get("location") or "fridge"))}

    @router.get("/kitchen/waste")
    async def get_waste(device: authed, days: int = 90) -> dict[str, Any]:
        """Thrown-away log: {"items": [{id, product_id, product, qty, unit, date, added_by_instance}]}."""
        return {"items": st.waste(max(1, min(days, 3650)))}

    @router.get("/kitchen/expiring")
    async def get_expiring(device: authed, days: int = 3) -> dict[str, Any]:
        return {"items": [s.json() for s in st.expiring(max(0, min(days, 60)))]}

    @router.get("/kitchen/use-it-up")
    async def get_use_it_up(device: authed, days: int = 3) -> dict[str, Any]:
        """{"items": [{name, qty, unit, best_before, days_left}], "recipes": [top 3 {recipe, score, uses}]}"""
        items, sugg = svc.use_it_up(max(0, min(days, 30)))
        return {"items": [e.json() for e in items], "recipes": [x.json() for x in sugg]}

    @router.get("/kitchen/prices")
    async def get_prices(device: authed, name: str = "") -> dict[str, Any]:
        """Receipt unit prices of a product: {"series": [{product, unit, points: [{date, price}], latest, min,
        max, median}]}; empty when Lidl receipts are off or the product was never bought."""
        return {"series": svc.prices.history(name, 1) if svc.prices is not None else []}

    @router.get("/kitchen/recipes")
    async def get_recipes(device: authed, q: str | None = None) -> dict[str, Any]:
        """Recipes A-Z (case-insensitive), each with `share` (0..1 of required ingredients in stock), the
        ingredient names and their product aliases (`aliases`), so the app can search and sort locally."""
        found = st.recipe_find(q)
        cover = {c.recipe.id: c for c in st.cookable(None, 1_000_000)}
        aliases = {p.id: p.aliases for p in st.products()}
        out = []
        for r in sorted(found, key=lambda r: (r.title.casefold(), r.id)):
            c = cover.get(r.id)
            ing = r.ingredients
            names = [i.name for i in ing]
            alias = sorted({a for i in ing for a in aliases.get(i.product_id, [])})
            out.append(
                {
                    **r.json(full=False),
                    "share": round(c.share if c else 0.0, 3),
                    "judged": c.judged if c else 0,
                    "untracked": len(c.untracked) if c else 0,
                    "ingredients": names,
                    "aliases": alias,
                }
            )
        return {"recipes": out}

    @router.get("/kitchen/recipes/{recipe_id}")
    async def get_recipe(recipe_id: int, device: authed, servings: int | None = None) -> dict[str, Any]:
        r = st.recipe(recipe_id)
        if r is None:
            raise HTTPException(404, "no such recipe")
        return {**r.json(), "coverage": st.coverage(recipe_id, servings).json()}

    @router.delete("/kitchen/recipes/{recipe_id}")
    async def delete_recipe(recipe_id: int, device: authed) -> dict[str, Any]:
        """Removes the recipe with its photo and cook log; stock and products stay."""
        if st.recipe(recipe_id) is None:  # by id only: recipe_delete would also match a title
            raise HTTPException(404, "no such recipe")
        r = _errors(lambda: st.recipe_delete(recipe_id))
        return {"ok": True, "deleted": {"id": r.id, "title": r.title}}

    @router.put("/kitchen/recipes/{recipe_id}/image")
    async def put_recipe_image(recipe_id: int, request: Request, device: authed) -> dict[str, Any]:
        """The finished-dish photo: multipart `file` or a raw image body (JPEG/PNG/WebP, <= 15 MB).
        Re-encoded server-side (max 1280 px, JPEG, no EXIF/GPS) plus a 320 px thumb; replaces the old one."""
        if st.recipe(recipe_id) is None:
            raise HTTPException(404, "no such recipe")
        declared = request.headers.get("content-length")
        if declared is None or not declared.isdigit():
            raise HTTPException(411, "Content-Length required")
        if int(declared) > images.MAX_UPLOAD_BYTES + 64 * 1024:
            raise HTTPException(413, "photo too large")
        ctype = request.headers.get("content-type", "").split(";")[0].strip().lower()
        if ctype == "multipart/form-data":
            form = await request.form(max_files=1, max_fields=2)
            try:
                files = [f for f in form.getlist("file") if not isinstance(f, str)]
                if files and not (files[0].content_type or "image/").startswith("image/"):
                    raise HTTPException(415, "send an image")
                blob = await files[0].read(images.MAX_UPLOAD_BYTES + 1) if files else b""
            finally:
                await form.close()
        elif ctype.startswith("image/"):
            blob = await request.body()
        else:
            raise HTTPException(415, "send an image")
        if len(blob) > images.MAX_UPLOAD_BYTES:
            raise HTTPException(413, "photo too large")
        if not blob:
            raise HTTPException(400, "no image")
        try:  # about half a second on a Raspberry Pi: not on the loop that answers everyone else
            full, thumb = await asyncio.to_thread(images.process, blob)
        except ValueError as e:
            raise HTTPException(400, str(e)) from None
        r = _errors(lambda: st.recipe_image_set(recipe_id, full, thumb))
        return {"ok": True, "recipe": r.json(full=False)}

    @router.delete("/kitchen/recipes/{recipe_id}/image")
    async def delete_recipe_image(recipe_id: int, device: authed) -> dict[str, Any]:
        r = _errors(lambda: st.recipe_image_clear(recipe_id))
        return {"ok": True, "recipe": r.json(full=False)}

    @router.get("/kitchen/recipes/{recipe_id}/image")
    async def get_recipe_image(recipe_id: int, device: authed, size: str | None = None) -> FileResponse:
        """The photo (`?size=thumb`: 320 px). Immutable per `v`: the recipe JSON's URL changes with it."""
        path = st.recipe_image_path(recipe_id, thumb=size == "thumb")
        if path is None:
            raise HTTPException(404, "no photo")
        headers = {"Cache-Control": "private, max-age=31536000, immutable", "ETag": f'"{path.stem}"'}
        return FileResponse(path, media_type="image/jpeg", headers=headers)

    @router.post("/kitchen/recipes")
    async def post_recipe(request: Request, device: authed) -> dict[str, Any]:
        """{"title", "ingredients": [{name, qty?, unit?, optional?}], steps?, servings?, time_min?, tags?,
        source_url?, notes?}"""
        data = await read_json(request, cap)
        steps, tags = data.get("steps") or [], data.get("tags") or []
        if not isinstance(steps, list) or not isinstance(tags, list):
            raise HTTPException(400, "steps and tags must be lists")
        ingredients = data.get("ingredients")
        if not isinstance(ingredients, list):
            raise HTTPException(400, "ingredients must be a list")
        if not isinstance(data.get("servings") or 2, int | float | str):
            raise HTTPException(400, "servings must be a number")
        r = _errors(
            lambda: st.recipe_add(
                str(data.get("title") or ""),
                ingredients,
                [str(s) for s in steps],
                int(data.get("servings") or 2),
                data.get("time_min"),
                [str(t) for t in tags],
                data.get("source_url"),
                data.get("notes"),
            )
        )
        return {"ok": True, "recipe": r.json()}

    @router.post("/kitchen/recipes/{recipe_id}/cooked")
    async def post_cooked(recipe_id: int, request: Request, device: authed) -> dict[str, Any]:
        """{"servings"?}: subtracts the ingredients from stock and logs it."""
        data = await read_json(request, cap)
        r, used = _errors(lambda: st.cooked(recipe_id, _int(data.get("servings"))))
        rows = [{"name": n, "qty": q, "unit": u} for n, q, u in used]
        return {"ok": True, "recipe": r.json(full=False), "used": rows}

    @router.post("/kitchen/recipes/{recipe_id}/shop-missing")
    async def post_shop_missing(recipe_id: int, request: Request, device: authed) -> dict[str, Any]:
        """{"servings"?}: puts what is missing for the recipe on the shopping list."""
        data = await read_json(request, cap)
        added = _errors(lambda: st.shop_missing(recipe_id, _int(data.get("servings"))))
        return {"ok": True, "added": [i.json() for i in added], **shopping()}

    @router.get("/kitchen/cookable")
    async def get_cookable(device: authed, servings: int | None = None, limit: int = 10) -> dict[str, Any]:
        sv = servings if servings and 0 < servings < 100 else None
        return {"recipes": [c.json() for c in st.cookable(sv, max(1, min(limit, 50)))]}

    @router.post("/kitchen/purchases")
    async def post_purchases(request: Request, device: authed) -> dict[str, Any]:
        """{"items": [{name|barcode, qty?, unit?, location?, best_before?}]} → stock + ticked off the list."""
        data = await read_json(request, cap)
        try:
            res = await svc.purchases_add(data.get("items"))  # type: ignore[arg-type]
        except ValueError as e:
            raise HTTPException(400, str(e)) from None
        return {"ok": True, **res}

    @router.post("/kitchen/stocktake/analyze")
    async def post_stocktake_analyze(request: Request, device: authed) -> dict[str, Any]:
        """Multipart: location + (1-3 `file` images | `text`) -> {"location", "rows": [proposal rows]}.
        Nothing is written; photos are deleted right after analysis."""
        declared = request.headers.get("content-length")
        if declared is None or not declared.isdigit():
            raise HTTPException(411, "Content-Length required")
        if int(declared) > STOCKTAKE_MAX_BYTES + 64 * 1024:
            raise HTTPException(413, "photos too large")
        form = await request.form(max_files=MAX_IMAGES, max_fields=4)
        try:
            loc = str(form.get("location") or "")
            text = form.get("text")
            blobs = [
                await f.read(STOCKTAKE_MAX_BYTES + 1) for f in form.getlist("file") if not isinstance(f, str)
            ]
        finally:
            await form.close()
        if sum(len(b) for b in blobs) > STOCKTAKE_MAX_BYTES:
            raise HTTPException(413, "photos too large")
        stk = for_service(svc)
        try:
            if blobs:
                rows = await stk.analyze_images(loc, blobs)
            elif isinstance(text, str) and text.strip():
                rows = await stk.analyze_text(loc, text)
            else:
                raise ValueError("send photos (file) or text")
        except ValueError as e:
            raise HTTPException(400, str(e)) from None
        except Exception as e:  # model failure: report, don't crash
            log.warning("stocktake analyze failed: %s", type(e).__name__)
            raise HTTPException(502, "could not analyze, try again") from None
        return {"location": loc, "rows": rows}

    @router.post("/kitchen/stocktake/apply")
    async def post_stocktake_apply(request: Request, device: authed) -> dict[str, Any]:
        """{"location", "rows": [{product_id|name, qty, unit, remove?, category?, move?,
        from_location?}]}: sets quantities. A row seen here but stocked elsewhere moves
        (the old place is cleared) unless move=false."""
        data = await read_json(request, cap)
        summary = _errors(lambda: for_service(svc).apply(str(data.get("location") or ""), data.get("rows")))
        return {"ok": True, "summary": summary, **stock()}

    @router.get("/kitchen/duplicates")
    async def get_duplicates(device: authed) -> dict[str, Any]:
        """In two places: {"items": [{product_id, name, places: [{location, qty, unit}]}]}."""
        return {"items": duplicates(st)}

    @router.post("/kitchen/duplicates")
    async def post_duplicates(request: Request, device: authed) -> dict[str, Any]:
        """{"product_id", "keep": "<location>"|"both"}: keep only that place (or both = dismiss)."""
        data = await read_json(request, cap)
        pid = data.get("product_id")
        if isinstance(pid, bool) or not isinstance(pid, int):
            raise HTTPException(400, "product_id must be an integer")
        _errors(lambda: tidy_duplicate(st, pid, str(data.get("keep") or "")))
        return {"ok": True, **stock(), "duplicates": duplicates(st)}

    @router.post("/kitchen/products/family")
    async def post_product_family(request: Request, device: authed) -> dict[str, Any]:
        """{"ids": [product ids], "family": "<name>"|null}: link products as similar (null clears).
        Returns {"products": [{id, name, family, ...}]}."""
        data = await read_json(request, cap)
        ids = data.get("ids")
        if not isinstance(ids, list) or not ids or not all(type(i) is int for i in ids):
            raise HTTPException(400, "ids must be a non-empty list of integers")
        fam = data.get("family")
        if fam is not None and not isinstance(fam, str):
            raise HTTPException(400, "family must be a string or null")
        try:
            products = st.set_family(ids, fam)
        except LookupError as e:
            raise HTTPException(404, str(e)) from None
        return {"products": [p.json() for p in products]}

    add_draft_routes(router, svc, authed, read_json, cap)

    @router.get("/kitchen/barcode/{code}")
    async def get_barcode(code: str, device: authed) -> dict[str, Any]:
        try:
            return await svc.barcode_lookup(code)
        except ValueError as e:
            raise HTTPException(400, str(e)) from None
        except LookupFailed as e:
            raise HTTPException(502, str(e)) from None


def _ref(data: dict[str, Any]) -> str:
    ref = data.get("id", data.get("name"))
    if ref is None or str(ref).strip() == "":
        raise ValueError("id or name required")
    return str(ref)


def _int(v: Any) -> int | None:
    if v is None or v == "":
        return None
    if isinstance(v, bool) or not isinstance(v, int) or not 0 < v < 100:
        raise HTTPException(400, "servings must be an integer 1-99")
    return v


def add_draft_routes(
    router: APIRouter, svc: KitchenService, authed: Any, read_json: ReadJson, cap: int
) -> None:
    """Recipe drafts: every intake path (link, photo, text, manual form) lands in one reviewable draft."""
    st = svc.store

    def imp() -> Any:
        if svc.importer is None:
            raise HTTPException(503, "recipe import is not available yet")
        return svc.importer

    def one(did: str) -> dict[str, Any]:
        return {"draft": _errors(lambda: imp().draft_json(did))}

    async def made(coro: Awaitable[Any], origin: str) -> dict[str, Any]:
        try:
            d = await coro
        except HTTPException:
            raise
        except (ValueError, LookupError) as e:
            raise HTTPException(400, str(e)) from None
        except Exception as e:  # fetch / model failure: report, don't crash
            log.warning("recipe draft (%s) failed: %s", origin, type(e).__name__)
            raise HTTPException(502, "could not read the recipe, try again") from None
        return one(imp().add_draft(d, origin))

    @router.get("/kitchen/recipe-drafts")
    async def get_drafts(device: authed) -> dict[str, Any]:
        return {"drafts": imp().drafts_json()}

    @router.post("/kitchen/recipe-drafts")
    async def post_draft(request: Request, device: authed) -> dict[str, Any]:
        """{"url"} | {"text"} | {"manual": {title, servings?, time_min?, tags?, ingredients: [line|obj],
        steps?}} -> {"draft"}. Links use the page's schema.org data (no model) when it has it."""
        data = await read_json(request, cap)
        i = imp()
        if isinstance(data.get("url"), str) and data["url"].strip():
            url = data["url"].strip()
            if not url.lower().startswith(("http://", "https://")):
                raise HTTPException(400, "url must start with http:// or https://")
            return await made(i.from_url(url), "link")
        if isinstance(data.get("text"), str) and data["text"].strip():
            text = data["text"].strip()
            if len(text) > 20_000:
                raise HTTPException(400, "text too long")
            return await made(i.from_text(text), "text")
        manual = data.get("manual")
        if isinstance(manual, dict):
            return await made(_manual(manual), "manual")
        raise HTTPException(400, "send url, text or manual")

    @router.post("/kitchen/recipe-drafts/photo")
    async def post_draft_photo(request: Request, device: authed) -> dict[str, Any]:
        """Multipart: 1-3 `file` images (cookbook page, card, screenshot) -> {"draft"}. One model call;
        the photos are deleted right after they were read."""
        declared = request.headers.get("content-length")
        if declared is None or not declared.isdigit():
            raise HTTPException(411, "Content-Length required")
        if int(declared) > STOCKTAKE_MAX_BYTES + 64 * 1024:
            raise HTTPException(413, "photos too large")
        form = await request.form(max_files=MAX_PHOTOS, max_fields=2)
        try:
            blobs = [
                await f.read(STOCKTAKE_MAX_BYTES + 1) for f in form.getlist("file") if not isinstance(f, str)
            ]
        finally:
            await form.close()
        if sum(len(b) for b in blobs) > STOCKTAKE_MAX_BYTES:
            raise HTTPException(413, "photos too large")
        return await made(imp().from_photos(blobs), "photo")

    @router.post("/kitchen/recipe-drafts/pdf")
    async def post_draft_pdf(request: Request, device: authed) -> dict[str, Any]:
        """Multipart: one `file` PDF (cookbook export, printed page, scan; <= 15 MB) -> {"draft"}. The text
        layer is parsed locally; a scan sends its first pages as images. The file is deleted after reading."""
        declared = request.headers.get("content-length")
        if declared is None or not declared.isdigit():
            raise HTTPException(411, "Content-Length required")
        if int(declared) > STOCKTAKE_MAX_BYTES + 64 * 1024:
            raise HTTPException(413, "PDF too large")
        form = await request.form(max_files=1, max_fields=2)
        try:
            files = [f for f in form.getlist("file") if not isinstance(f, str)]
            blob = await files[0].read(STOCKTAKE_MAX_BYTES + 1) if files else b""
        finally:
            await form.close()
        if len(blob) > STOCKTAKE_MAX_BYTES:
            raise HTTPException(413, "PDF too large")
        if not blob.startswith(b"%PDF"):
            raise HTTPException(400, "send a PDF file")
        return await made(imp().from_pdf(blob), "pdf")

    @router.post("/kitchen/recipes/{recipe_id}/edit")
    async def post_recipe_edit(recipe_id: int, device: authed) -> dict[str, Any]:
        """-> {"draft"} of a saved recipe (`edit_id` set); saving it changes that recipe in place."""
        return one(_errors(lambda: imp().edit_recipe(recipe_id)))

    @router.get("/kitchen/recipe-drafts/{draft_id}")
    async def get_draft(draft_id: str, device: authed) -> dict[str, Any]:
        return one(draft_id)

    @router.patch("/kitchen/recipe-drafts/{draft_id}")
    async def patch_draft(draft_id: str, request: Request, device: authed) -> dict[str, Any]:
        """{title?, servings?, time_min?, tags?, steps?, source_url?, ingredients?: [{name, qty, unit, note,
        product_id?, new_product?} | "200 g Mehl"]} -> {"draft"} (re-matched, duplicate re-checked)."""
        data = await read_json(request, cap)
        _errors(lambda: imp().update(draft_id, data))
        return one(draft_id)

    @router.post("/kitchen/recipe-drafts/{draft_id}/tidy")
    async def post_draft_tidy(draft_id: str, request: Request, device: authed) -> dict[str, Any]:
        """{"note"?} -> {"draft"}: one model call sorts a badly read recipe (ingredients that ended up in the
        steps, units inside names). Nothing may get lost: such an answer is refused (`422`)."""
        data = await read_json(request, cap)
        try:
            await imp().tidy(draft_id, str(data.get("note") or ""))
        except LookupError as e:
            raise HTTPException(404, str(e)) from None
        except ValueError as e:
            raise HTTPException(422, str(e)) from None
        except Exception as e:
            log.warning("recipe tidy failed: %s", type(e).__name__)
            raise HTTPException(502, "could not tidy the recipe, try again") from None
        return one(draft_id)

    @router.post("/kitchen/recipe-drafts/{draft_id}/save")
    async def post_draft_save(draft_id: str, request: Request, device: authed) -> dict[str, Any]:
        """{"update"?: bool}: saves the recipe. A flagged duplicate without `update` answers
        {"ok": false, "draft", "duplicate"}: update=true replaces it, false keeps both."""
        data = await read_json(request, cap)
        upd = data.get("update")
        if upd is not None and not isinstance(upd, bool):
            raise HTTPException(400, "update must be true or false")
        r = _errors(lambda: imp().commit(draft_id, upd))
        if r is None:
            d = one(draft_id)
            return {"ok": False, **d, "duplicate": d["draft"]["duplicate"]}
        return {"ok": True, "recipe": r.json()}

    @router.delete("/kitchen/recipe-drafts/{draft_id}")
    async def delete_draft(draft_id: str, device: authed) -> dict[str, Any]:
        _errors(lambda: imp().discard(draft_id))
        return {"ok": True}

    @router.post("/kitchen/ingredients/parse")
    async def post_parse_lines(request: Request, device: authed) -> dict[str, Any]:
        """{"lines": ["200g Mehl", ...]} -> {"items": [{name, qty, unit, note, unsure, product_id,
        product_name}]}: the local line parser (no model) for the manual form."""
        data = await read_json(request, cap)
        lines = data.get("lines")
        if not isinstance(lines, list) or len(lines) > 200:
            raise HTTPException(400, "lines must be a list (at most 200)")
        out = []
        for line in lines:
            i = parse_ingredient_line(str(line)[:200])
            p = st.find_product(i.name) if i.name.strip() else None
            row = {**i.json(), "unsure": i.unsure, "product_id": p.id if p else None}
            out.append({**row, "product_name": p.name if p else None})
        return {"items": out}

    @router.get("/kitchen/products")
    async def get_products(device: authed, q: str | None = None, limit: int = 50) -> dict[str, Any]:
        """Kitchen products (to match a recipe line): name or alias contains `q`."""
        key = name_key(q or "")
        rows = [
            {
                "id": p.id,
                "name": p.name,
                "aliases": p.aliases,
                "unit": p.default_unit,
                "category": p.category,
                "family": p.family,
            }
            for p in st.products()
            if not key or key in name_key(p.name) or any(key in name_key(a) for a in p.aliases)
        ]
        return {"products": rows[: max(1, min(limit, 500))]}


async def _manual(data: dict[str, Any]) -> DraftRecipe:
    """The app's manual form: lines like "200g Mehl" go through the same local parser."""
    d = DraftRecipe(str(data.get("title") or "").strip() or "Recipe")
    apply_edits(d, data)
    return d
