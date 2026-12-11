"""``/api/v1/kitchen/...`` for the companion app (mounted by ``app_api.api.app_api_router``, same auth).
No `from __future__ import annotations`: FastAPI reads the (runtime) ``authed`` annotation."""

import logging
from collections.abc import Awaitable, Callable
from typing import Any

from fastapi import APIRouter, HTTPException, Request

from .off import LookupFailed
from .service import KitchenService
from .stocktake import MAX_IMAGES, duplicates, for_service, tidy_duplicate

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
        return {"items": items, "locations": st.locations()}

    @router.get("/kitchen/shopping")
    async def get_shopping(device: authed) -> dict[str, Any]:
        return shopping()

    @router.post("/kitchen/shopping")
    async def post_shopping(request: Request, device: authed) -> dict[str, Any]:
        """{"action": "add", "items": [{name, qty?, unit?}]} | {"action": "check", "id", location?, qty?,
        unit?, best_before?} | {"action": "remove", "id"} | {"action": "clear"}"""
        data = await read_json(request, cap)
        action = data.get("action")

        def run() -> None:
            if action == "add":
                items = data.get("items")
                if not isinstance(items, list) or not items or not all(isinstance(i, dict) for i in items):
                    raise ValueError("items must be a non-empty list of objects")
                for i in items:
                    st.shopping_add(str(i.get("name") or ""), i.get("qty"), i.get("unit"))
            elif action == "check":
                extra = (data.get(k) for k in ("location", "qty", "unit", "best_before"))
                st.shopping_check(_ref(data), *extra)
            elif action == "remove":
                st.shopping_remove(_ref(data))
            elif action == "clear":
                st.shopping_clear_checked()
            else:
                raise ValueError("action must be add, check, remove or clear")

        _errors(run)
        return {"ok": True, **shopping()}

    @router.get("/kitchen/stock")
    async def get_stock(device: authed, location: str | None = None) -> dict[str, Any]:
        return _errors(lambda: stock(location))

    @router.post("/kitchen/stock")
    async def post_stock(request: Request, device: authed) -> dict[str, Any]:
        """{"action": "add"|"remove"|"set", "name", qty?, unit?, location?, best_before?, min_qty?}"""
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
            else:
                raise ValueError("action must be add, remove or set")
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
        return {"recipes": [r.json(full=False) for r in st.recipe_find(q)]}

    @router.get("/kitchen/recipes/{recipe_id}")
    async def get_recipe(recipe_id: int, device: authed, servings: int | None = None) -> dict[str, Any]:
        r = st.recipe(recipe_id)
        if r is None:
            raise HTTPException(404, "no such recipe")
        return {**r.json(), "coverage": st.coverage(recipe_id, servings).json()}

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
