"""Recipe dish photos: upload (multipart/raw), replace, delete, get + thumb, size limit, wrong type, EXIF
stripped, files removed with the recipe, path safety, carried over on import "update". Fakes only."""

import io
from datetime import date
from typing import Annotated, Any

import httpx
import pytest
from fastapi import APIRouter, Depends, FastAPI
from PIL import Image

from personal_claude_assistant.kitchen import images
from personal_claude_assistant.kitchen.api import add_kitchen_routes
from personal_claude_assistant.kitchen.service import KitchenService
from personal_claude_assistant.kitchen.store import KitchenStore

AUTHED = Annotated[Any, Depends(lambda: None)]


def jpeg(w: int = 2000, h: int = 1000, gps: bool = False) -> bytes:
    img = Image.new("RGB", (w, h), (200, 80, 40))
    exif = Image.Exif()
    if gps:
        exif[0x8825] = {1: "N", 2: (52.0, 31.0, 0.0)}  # GPS IFD
        exif[0x010F] = "PhoneMaker"
    out = io.BytesIO()
    img.save(out, "JPEG", exif=exif.tobytes())
    return out.getvalue()


@pytest.fixture
def store(tmp_path):
    s = KitchenStore(tmp_path / "kitchen" / "kitchen.db", today=lambda: date(2026, 12, 21))
    yield s
    s.close()


@pytest.fixture
def rid(store):
    return store.recipe_add("Pasta", [{"name": "Nudeln", "qty": 200, "unit": "g"}], ["Kochen"], 2).id


@pytest.fixture
def api(store):
    async def read_json(request, cap):
        return {}

    app = FastAPI()
    router = APIRouter(prefix="/api/v1")
    add_kitchen_routes(router, KitchenService(store), AUTHED, read_json, 1000)
    app.include_router(router)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")


def files(store):
    return sorted(p.name for p in store.images_dir.iterdir()) if store.images_dir.exists() else []


async def test_upload_multipart_get_and_thumb(api, store, rid):
    r = await api.put(f"/api/v1/kitchen/recipes/{rid}/image", files={"file": ("a.jpg", jpeg(), "image/jpeg")})
    assert r.status_code == 200
    url = r.json()["recipe"]["image"]
    assert url.startswith(f"/api/v1/kitchen/recipes/{rid}/image?v=")
    assert store.images_dir == store.images_dir.parent / "recipe-images"
    assert len(files(store)) == 2
    full = await api.get(url)
    assert full.status_code == 200 and full.headers["content-type"] == "image/jpeg"
    assert "immutable" in full.headers["cache-control"]
    assert max(Image.open(io.BytesIO(full.content)).size) == images.FULL_EDGE
    thumb = await api.get(f"/api/v1/kitchen/recipes/{rid}/image?size=thumb")
    assert max(Image.open(io.BytesIO(thumb.content)).size) == images.THUMB_EDGE
    detail = (await api.get(f"/api/v1/kitchen/recipes/{rid}")).json()
    listed = (await api.get("/api/v1/kitchen/recipes")).json()["recipes"][0]
    assert detail["image"] == listed["image"] == url


async def test_raw_body_replace_removes_old_file(api, store, rid):
    one = await api.put(
        f"/api/v1/kitchen/recipes/{rid}/image", content=jpeg(), headers={"content-type": "image/jpeg"}
    )
    old = files(store)
    two = await api.put(
        f"/api/v1/kitchen/recipes/{rid}/image", content=jpeg(800, 600), headers={"content-type": "image/jpeg"}
    )
    assert one.json()["recipe"]["image"] != two.json()["recipe"]["image"]
    assert len(files(store)) == 2 and not set(old) & set(files(store))


async def test_delete_photo_and_missing(api, store, rid):
    await api.put(
        f"/api/v1/kitchen/recipes/{rid}/image", content=jpeg(), headers={"content-type": "image/jpeg"}
    )
    r = await api.delete(f"/api/v1/kitchen/recipes/{rid}/image")
    assert r.status_code == 200 and r.json()["recipe"]["image"] is None
    assert files(store) == []
    assert (await api.get(f"/api/v1/kitchen/recipes/{rid}/image")).status_code == 404
    assert (await api.delete("/api/v1/kitchen/recipes/999/image")).status_code == 404


async def test_size_limit_and_wrong_types(api, rid, monkeypatch):
    monkeypatch.setattr(images, "MAX_UPLOAD_BYTES", 1000)
    big = await api.put(
        f"/api/v1/kitchen/recipes/{rid}/image", content=b"x" * 70_000, headers={"content-type": "image/jpeg"}
    )
    assert big.status_code == 413
    monkeypatch.setattr(images, "MAX_UPLOAD_BYTES", 15 * 1024 * 1024)
    txt = await api.put(
        f"/api/v1/kitchen/recipes/{rid}/image", content=b"hello", headers={"content-type": "text/plain"}
    )
    assert txt.status_code == 415
    pdf = await api.put(
        f"/api/v1/kitchen/recipes/{rid}/image", files={"file": ("a.pdf", b"%PDF-1.4", "application/pdf")}
    )
    assert pdf.status_code == 415
    fake = await api.put(
        f"/api/v1/kitchen/recipes/{rid}/image", content=b"not a jpeg", headers={"content-type": "image/jpeg"}
    )
    assert fake.status_code == 400
    nope = await api.put(
        "/api/v1/kitchen/recipes/999/image", content=jpeg(), headers={"content-type": "image/jpeg"}
    )
    assert nope.status_code == 404


def test_exif_and_gps_stripped():
    src = jpeg(gps=True)
    assert Image.open(io.BytesIO(src)).getexif()
    full, thumb = images.process(src)
    for b in (full, thumb):
        assert not Image.open(io.BytesIO(b)).getexif()
        assert b"PhoneMaker" not in b


def test_png_with_alpha_becomes_jpeg():
    out = io.BytesIO()
    Image.new("RGBA", (100, 50), (0, 0, 0, 0)).save(out, "PNG")
    full, _ = images.process(out.getvalue())
    assert Image.open(io.BytesIO(full)).format == "JPEG"


def test_recipe_delete_removes_files(store, rid):
    full, thumb = images.process(jpeg())
    store.recipe_image_set(rid, full, thumb)
    assert len(files(store)) == 2
    store.recipe_delete(rid)
    assert files(store) == []


def test_path_safety_ignores_tampered_column(store, rid, tmp_path):
    victim = tmp_path / "victim.jpg"
    victim.write_bytes(b"keep")
    store._db.execute("UPDATE recipes SET image=? WHERE id=?", ("../../victim.jpg", rid))
    store._db.commit()
    assert store.recipe_image_path(rid) is None
    store.recipe_image_clear(rid)
    assert victim.read_bytes() == b"keep"


async def test_non_int_id_rejected(api):
    assert (await api.get("/api/v1/kitchen/recipes/..%2F..%2Fkitchen.db/image")).status_code in (404, 422)


def test_image_moves_to_replacement_recipe(store, rid):
    full, thumb = images.process(jpeg())
    store.recipe_image_set(rid, full, thumb)
    new = store.recipe_add("Pasta 2", [{"name": "Nudeln", "qty": 250, "unit": "g"}], ["Kochen"], 2)
    store.recipe_image_move(rid, new.id)
    store.recipe_delete(rid)
    moved = store.recipe(new.id)
    assert moved and moved.image and moved.image.startswith(f"{new.id}-")
    assert store.recipe_image_path(new.id) is not None and len(files(store)) == 2


def test_older_rows_have_no_image(store, rid):
    assert store.recipe(rid).json()["image"] is None
