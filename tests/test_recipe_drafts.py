"""Recipe drafts: JSON-LD samples, the ingredient line parser (DE/EN), local text parsing, product matching,
duplicates, the draft lifecycle over the app API and the chat confirm card. Fakes only, no network."""

import io
import json
from datetime import date
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from PIL import Image

from personal_claude_assistant.app_api.api import app_api_router
from personal_claude_assistant.app_api.devices import DeviceStore
from personal_claude_assistant.channels.app_ch import AppChannel
from personal_claude_assistant.channels.app_log import AppLog
from personal_claude_assistant.core.feature import ChatRef
from personal_claude_assistant.kitchen.drafts_feature import (
    DISCARD,
    SAVE,
    RecipeDraftsFeature,
    draft_card,
    run_choice,
)
from personal_claude_assistant.kitchen.recipe_import import (
    DraftRecipe,
    RecipeImporter,
    jsonld_blocks,
    parse_ingredient_line,
    parse_jsonld,
    parse_text_local,
)
from personal_claude_assistant.kitchen.service import KitchenService
from personal_claude_assistant.kitchen.store import KitchenStore

# ---- JSON-LD samples (hand-written, shaped like common recipe sites) ------------------------------------

# Attributes in another order, single quotes, an HTML-escaped block and a non-recipe block first.
SAMPLE_ESCAPED = """<html><head>
<script type='application/ld+json' data-x="1">{"@type": "Organization", "name": "Shop"}</script>
<script data-id="r" type="application/ld+json">
{&quot;@context&quot;: &quot;https://schema.org&quot;, &quot;@type&quot;: &quot;Recipe&quot;,
 &quot;name&quot;: &quot;Linsensuppe&quot;, &quot;recipeYield&quot;: 4,
 &quot;recipeIngredient&quot;: [&quot;250 g Linsen&quot;, &quot;1 Zwiebel&quot;, &quot;1 l Gemüsebrühe&quot;],
 &quot;recipeInstructions&quot;: &quot;Zwiebel anschwitzen.\\nLinsen und Brühe dazu.&quot;}
</script></head><body>Suppe</body></html>"""

# mainEntity nesting, keywords as a list, instructions as plain strings, ISO durations with days.
SAMPLE_NESTED = {
    "@context": "https://schema.org",
    "@type": "WebPage",
    "mainEntity": {
        "@type": "Recipe",
        "name": "Sourdough Bread",
        "recipeYield": "1 loaf",
        "totalTime": "P1DT2H",
        "keywords": ["bread", "baking"],
        "recipeIngredient": ["500 g flour", "350 ml water", "10 g salt", "100 g starter"],
        "recipeInstructions": ["Mix everything.", "Proof overnight.", "Bake at 250 °C."],
    },
}


def page(data: Any) -> str:
    return f'<html><head><script type="application/ld+json">{json.dumps(data)}</script></head></html>'


def ing(d, name):
    return next(i for i in d.ingredients if i.name == name)


def test_jsonld_escaped_block_and_attribute_order():
    assert len(jsonld_blocks(SAMPLE_ESCAPED)) == 2
    d = parse_jsonld(SAMPLE_ESCAPED, "https://example.test/linsen")
    assert d is not None and d.name == "Linsensuppe" and d.servings == 4
    assert d.steps == ["Zwiebel anschwitzen.", "Linsen und Brühe dazu."]
    assert (ing(d, "Gemüsebrühe").qty, ing(d, "Gemüsebrühe").unit) == (1000, "ml")
    assert d.source == "https://example.test/linsen"


def test_jsonld_main_entity():
    d = parse_jsonld(page(SAMPLE_NESTED))
    assert d.name == "Sourdough Bread" and d.servings == 1 and d.time_min == 26 * 60
    assert d.tags == ["bread", "baking"] and len(d.steps) == 3
    assert ing(d, "water").qty == 350


def test_jsonld_broken_html_and_no_recipe():
    assert parse_jsonld("<html><script type='application/ld+json'>{not json</script>") is None
    assert parse_jsonld(page({"@type": "Recipe", "name": "Empty"})) is None  # no ingredients
    assert parse_jsonld("<div><script type='application/ld+json'>" + json.dumps(SAMPLE_NESTED)) is None


# ---- ingredient lines ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("line", "name", "qty", "unit", "note"),
    [
        ("200 g Mehl", "Mehl", 200, "g", None),
        ("200g Mehl", "Mehl", 200, "g", None),
        ("1/2 TL Salz", "Salz", 2.5, "ml", None),
        ("2 EL Öl", "Öl", 30, "ml", None),
        ("3 Eier", "Eier", 3, "pcs", None),
        ("1 Prise Salz", "Salz", 1, "prise", None),
        ("eine Prise Muskat", "Muskat", 1, "prise", None),
        ("2-3 Möhren", "Möhren", 2, "pcs", "2-3"),
        ("2–3 EL Zucker", "Zucker", 30, "ml", "2-3 EL"),
        ("Pfeffer nach Geschmack", "Pfeffer", None, "pcs", "nach Geschmack"),
        ("- 500 ml Milch", "Milch", 500, "ml", None),
        ("1 ½ cups flour", "flour", 360, "ml", None),
        ("a pinch of salt", "salt", 1, "prise", None),
        ("salt to taste", "salt", None, "pcs", "to taste"),
        ("2 cloves garlic, minced", "garlic", 2, "cloves", "minced"),
        ("3/4 lb butter", "butter", 340.2, "g", None),
    ],
)
def test_ingredient_lines(line, name, qty, unit, note):
    i = parse_ingredient_line(line)
    assert (i.name, i.qty, i.unit, i.note) == (name, qty, unit, note)
    assert not i.unsure


# ---- free text -------------------------------------------------------------------------------------------

LINES_DE = """Pfannkuchen für 4 Personen

Zutaten:
200 g Mehl
3 Eier
500 ml Milch
1 Prise Salz

Zubereitung:
1. Alles verrühren.
2. In der Pfanne ausbacken.
"""


def test_text_lines_parsed_locally():
    d = parse_text_local(LINES_DE)
    assert d is not None and d.name == "Pfannkuchen" and d.servings == 4
    assert [i.name for i in d.ingredients] == ["Mehl", "Eier", "Milch", "Salz"]
    assert d.steps == ["Alles verrühren.", "In der Pfanne ausbacken."]


def test_text_inline_dictation():
    d = parse_text_local(
        "Pfannkuchen für 4: 200 g Mehl, 3 Eier, 500 ml Milch… erst verrühren, dann ausbacken"
    )
    assert d is not None and d.name == "Pfannkuchen" and d.servings == 4
    assert [(i.name, i.qty) for i in d.ingredients] == [("Mehl", 200), ("Eier", 3), ("Milch", 500)]
    assert d.steps == ["Erst verrühren", "Dann ausbacken"]


def test_text_english_without_headers():
    text = "Pancakes\n1 cup flour\n2 eggs\n1 cup milk\nMix and fry in a hot pan until golden."
    d = parse_text_local(text)
    assert d is not None and d.name == "Pancakes" and len(d.ingredients) == 3
    assert d.steps == ["Mix and fry in a hot pan until golden."]


def test_prose_needs_the_model():
    assert parse_text_local("Oma macht den Kuchen immer mit Mehl und ein paar Äpfeln, ganz einfach.") is None
    assert parse_text_local("") is None


# ---- importer: matching, duplicates, lifecycle -----------------------------------------------------------


class FakeModel:
    def __init__(self, answer: dict[str, Any]) -> None:
        self.answer, self.calls = answer, []

    async def __call__(self, prompt: str, images: list[dict[str, Any]]) -> str:
        self.calls.append((prompt, images))
        return json.dumps(self.answer)


CARD = {
    "name": "Apfelkuchen",
    "servings": 8,
    "time_min": 60,
    "ingredients": [{"name": "Mehl", "qty": 250, "unit": "g"}, {"name": "Äpfel", "qty": 4, "unit": ""}],
    "steps": ["Backen."],
}


@pytest.fixture
def store(tmp_path: Path):
    s = KitchenStore(tmp_path / "k.db", today=lambda: date(2026, 12, 10))
    yield s
    s.close()


def make_importer(store, tmp_path, pages: dict[str, str] | None = None, answer=CARD):
    (tmp_path / "inbox").mkdir(exist_ok=True)

    async def fetch(url):
        if pages is None or url not in pages:
            raise RuntimeError("no network in tests")
        return url, pages[url]

    return RecipeImporter(store, FakeModel(answer), None, tmp_path / "inbox", fetch=fetch)


def test_product_matching_and_overrides(store, tmp_path):
    imp = make_importer(store, tmp_path)
    mehl = store.ensure_product("Weizenmehl", "g")
    store.update_product(mehl.id, aliases=["Mehl"])
    egg = store.ensure_product("Ei", "pcs")
    store.ensure_product("Butter", "g")
    d = DraftRecipe(
        "Test", ingredients=[parse_ingredient_line(x) for x in ("200 g Mehl", "3 Eier", "1 Butterkeks")]
    )
    did = imp.add_draft(d, "manual")
    j = imp.draft_json(did)
    rows = {r["typed"]: r for r in j["ingredients"]}
    assert rows["Mehl"]["product_id"] == mehl.id and rows["Mehl"]["name"] == "Weizenmehl"
    assert rows["Eier"]["product_id"] == egg.id
    assert rows["Butterkeks"]["match"] == "new" and rows["Butterkeks"]["suggestion"]["name"] == "Butter"
    # user picks another product for one line and "new product" for another
    edits = [dict(r) for r in j["ingredients"]]
    edits[2]["product_id"] = store.find_product("Butter").id
    edits[1].update(product_id=None, new_product=True, name="Wachteleier")
    j = imp.draft_json(did) if imp.update(did, {"ingredients": edits}) else None
    assert [r["name"] for r in j["ingredients"]] == ["Weizenmehl", "Wachteleier", "Butter"]
    assert j["ingredients"][1]["new_product"] and j["ingredients"][1]["product_id"] is None
    r = imp.commit(did)
    assert {i.name for i in r.ingredients} == {"Weizenmehl", "Wachteleier", "Butter"}


def test_duplicate_by_source_title_and_similarity(store, tmp_path):
    imp = make_importer(store, tmp_path)
    store.recipe_add(
        "Apfelkuchen vom Blech", [{"name": "Mehl", "qty": 1}], [], 2, None, [], "https://a.test/x/"
    )
    d = DraftRecipe("Ganz anders", ingredients=[parse_ingredient_line("1 Ei")], source="https://a.test/x")
    imp.prepare(d)
    assert d.duplicate_reason == "source"
    d = DraftRecipe("apfelkuchen vom blech", ingredients=[parse_ingredient_line("1 Ei")])
    imp.prepare(d)
    assert d.duplicate_reason == "title"
    d = DraftRecipe("Apfelkuchen vom Bleech", ingredients=[parse_ingredient_line("1 Ei")])
    imp.prepare(d)
    assert d.duplicate_reason == "similar" and d.duplicate_id == 1
    d = DraftRecipe("Linsensuppe", ingredients=[parse_ingredient_line("1 Ei")])
    assert imp.prepare(d).duplicate_id is None


async def test_text_draft_uses_no_model(store, tmp_path):
    imp = make_importer(store, tmp_path)
    d = await imp.from_text(LINES_DE)
    assert d.name == "Pfannkuchen" and not imp.extract.calls
    await imp.from_text("Mein Kuchen: Mehl, Äpfel und Liebe, so wie immer halt.")
    assert len(imp.extract.calls) == 1


async def test_photo_draft_one_vision_call(store, tmp_path):
    imp = make_importer(store, tmp_path)
    buf = io.BytesIO()
    Image.new("RGB", (16, 16), "white").save(buf, "PNG")
    d = await imp.from_photos([buf.getvalue()])
    prompt, images = imp.extract.calls[0]
    assert d.name == "Apfelkuchen" and images and images[0]["type"] == "image"
    assert not list((tmp_path / "inbox").iterdir())  # temp photos are gone
    with pytest.raises(ValueError):
        await imp.from_photos([])


async def test_chat_photo_deleted_after_extraction(store, tmp_path):
    imp = make_importer(store, tmp_path)
    photo = tmp_path / "inbox" / "card.png"
    Image.new("RGB", (16, 16), "white").save(photo)
    out = await imp.import_recipe(str(photo))
    assert "Draft d1" in out and "show_recipe_draft" in out and not photo.exists()


def test_drafts_survive_restart_and_are_capped(store, tmp_path):
    imp = make_importer(store, tmp_path)
    for n in range(32):
        imp.add_draft(DraftRecipe(f"R{n}", ingredients=[parse_ingredient_line("1 Ei")]), "text")
    assert len(imp.drafts) == 30 and "d1" not in imp.drafts
    again = make_importer(store, tmp_path)
    assert set(again.drafts) == set(imp.drafts) and again.draft("d32").origin == "text"


# ---- API -------------------------------------------------------------------------------------------------


@pytest.fixture
def api(tmp_path, store):
    clock = lambda: 1_000_000.0  # noqa: E731
    log = AppLog(tmp_path / "app.db", keep_events=20, clock=clock)
    ch = AppChannel(log, "42", clock=clock)
    devices = DeviceStore(tmp_path / "app.db", clock=clock)
    code, _ = devices.new_code("42")
    token, _ = devices.redeem(code, "Phone")
    svc = KitchenService(store)
    svc.importer = make_importer(store, tmp_path, {"https://r.test/carbonara": page(SAMPLE_NESTED)})
    app = FastAPI()
    app.include_router(app_api_router(ch, devices, clock=clock, wall=clock, kitchen=svc))
    c = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")
    yield c, {"Authorization": f"Bearer {token}"}, svc
    log.close()
    devices.close()


async def test_api_draft_lifecycle(api):
    c, auth, svc = api
    base = "/api/v1/kitchen/recipe-drafts"
    r = await c.post(base, headers=auth, json={"url": "https://r.test/carbonara"})
    assert r.status_code == 200
    d = r.json()["draft"]
    assert d["title"] == "Sourdough Bread" and d["origin"] == "link" and d["duplicate"] is None
    assert d["source_url"] == "https://r.test/carbonara" and not svc.importer.extract.calls
    did = d["id"]
    r = await c.patch(f"{base}/{did}", headers=auth, json={"title": "Bread", "servings": 2, "tags": ["x"]})
    assert r.json()["draft"]["title"] == "Bread" and r.json()["draft"]["servings"] == 2
    assert [x["id"] for x in (await c.get(base, headers=auth)).json()["drafts"]] == [did]
    r = await c.post(f"{base}/{did}/save", headers=auth, json={})
    assert r.json()["ok"] and r.json()["recipe"]["source_url"] == "https://r.test/carbonara"
    assert (await c.get(f"{base}/{did}", headers=auth)).status_code == 404
    # the same link again: flagged duplicate, needs a decision
    did = (await c.post(base, headers=auth, json={"url": "https://r.test/carbonara"})).json()["draft"]["id"]
    r = await c.post(f"{base}/{did}/save", headers=auth, json={})
    assert r.json()["ok"] is False and r.json()["duplicate"]["reason"] == "source"
    r = await c.post(f"{base}/{did}/save", headers=auth, json={"update": True})
    assert r.json()["ok"] and len(svc.store.recipes()) == 1
    # discard
    did = (await c.post(base, headers=auth, json={"text": LINES_DE})).json()["draft"]["id"]
    assert (await c.delete(f"{base}/{did}", headers=auth)).json()["ok"]
    assert (await c.delete(f"{base}/{did}", headers=auth)).status_code == 404


async def test_api_manual_photo_parse_products_and_errors(api):
    c, auth, svc = api
    base = "/api/v1/kitchen/recipe-drafts"
    manual = {
        "title": "Rührei",
        "servings": 1,
        "ingredients": ["3 Eier", "1 Prise Salz"],
        "steps": ["Rühren."],
    }
    d = (await c.post(base, headers=auth, json={"manual": manual})).json()["draft"]
    assert d["origin"] == "manual" and [i["unit"] for i in d["ingredients"]] == ["pcs", "prise"]
    buf = io.BytesIO()
    Image.new("RGB", (8, 8)).save(buf, "PNG")
    r = await c.post(f"{base}/photo", headers=auth, files=[("file", ("a.png", buf.getvalue(), "image/png"))])
    assert r.status_code == 200 and r.json()["draft"]["origin"] == "photo"
    r = await c.post(
        "/api/v1/kitchen/ingredients/parse", headers=auth, json={"lines": ["200g Mehl", "2-3 Eier"]}
    )
    items = r.json()["items"]
    assert (items[0]["name"], items[0]["qty"], items[0]["unit"]) == ("Mehl", 200, "g") and items[1][
        "qty"
    ] == 2
    svc.store.ensure_product("Eier", "pcs")
    prods = (await c.get("/api/v1/kitchen/products?q=eier", headers=auth)).json()["products"]
    assert [p["name"] for p in prods] == ["Eier"]
    assert (await c.post(base, headers=auth, json={"url": "ftp://x"})).status_code == 400
    assert (await c.post(base, headers=auth, json={"url": "https://offline.test/"})).status_code == 502
    assert (await c.post(base, headers=auth, json={})).status_code == 400
    assert (await c.post(base, headers=auth, json={"manual": {"title": "x"}})).status_code == 400


# ---- chat card -------------------------------------------------------------------------------------------


class Chan:
    name = "discord"

    def __init__(self) -> None:
        self.sent: list[Any] = []

    async def send(self, m):
        self.sent.append(m)
        return ["1"]


async def test_card_and_choices(store, tmp_path):
    imp = make_importer(store, tmp_path)
    did = imp.add_draft(DraftRecipe("Rührei", ingredients=[parse_ingredient_line("3 Eier")]), "chat")
    text, card, buttons = draft_card(imp, did)
    assert card.title == "Recipe: Rührei" and set(buttons) == {"Save", "Discard"} and "3 Eier" in text
    assert run_choice(imp, SAVE, {"draft_id": did}).startswith("Saved recipe #1")
    assert "gone" in run_choice(imp, SAVE, {"draft_id": did})
    did = imp.add_draft(DraftRecipe("Rührei", ingredients=[parse_ingredient_line("2 Eier")]), "chat")
    _, card, buttons = draft_card(imp, did)
    assert set(buttons) == {"Update", "Keep both", "Discard"} and "update it or keep both" in card.footer
    assert "already exists" in run_choice(imp, SAVE, {"draft_id": did})
    assert run_choice(imp, SAVE, buttons["Keep both"][1]).startswith("Saved recipe #2")
    did = imp.add_draft(DraftRecipe("X", ingredients=[parse_ingredient_line("1 Ei")]), "chat")
    assert run_choice(imp, DISCARD, {"draft_id": did}) == "Recipe draft discarded."


async def test_feature_show_tool_and_inbox(store, tmp_path):
    from personal_claude_assistant.core.feature import FeatureContext

    svc = KitchenService(store)
    svc.importer = make_importer(store, tmp_path)
    chan = Chan()
    f = RecipeDraftsFeature()
    ctx = FeatureContext(
        settings=None, channels={"discord": chan}, data_dir=tmp_path, services={"kitchen": svc}
    )
    assert f.build(ctx, None) is svc
    did = svc.importer.add_draft(DraftRecipe("Rührei", ingredients=[parse_ingredient_line("3 Eier")]), "chat")
    assert [i["open"] for i in f.inbox_items()] == ["recipes"]
    out = await f.show(ChatRef("discord", "c1", "discord:c1"), did)
    assert "confirm card" in out and chan.sent and chan.sent[0].card.title == "Recipe: Rührei"
    servers = f.turn_servers(ChatRef("discord", "c1", "discord:c1"))
    assert servers["recipe_drafts"][1] == ["mcp__recipe_drafts__show_recipe_draft"]


# ---- PDF import -------------------------------------------------------------------------------------------


def text_pdf(lines: list[str]) -> bytes:
    """A tiny one-page PDF with a text layer, built by hand."""
    body = "BT /F1 12 Tf 14 TL 40 700 Td " + " T* ".join(f"({ln}) Tj" for ln in lines) + " ET"
    objs = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
        "/Resources << /Font << /F1 5 0 R >> >> >>",
        f"<< /Length {len(body)} >>\nstream\n{body}\nendstream",
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out, offs = b"%PDF-1.4\n", []
    for n, o in enumerate(objs, 1):
        offs.append(len(out))
        out += f"{n} 0 obj\n{o}\nendobj\n".encode()
    x = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    out += b"".join(f"{o:010d} 00000 n \n".encode() for o in offs)
    return out + f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{x}\n%%EOF".encode()


def scan_pdf(pages: int = 1) -> bytes:
    buf = io.BytesIO()
    imgs = [Image.new("RGB", (40 + n, 40), "white") for n in range(pages)]
    imgs[0].save(buf, "PDF", save_all=True, append_images=imgs[1:])
    return buf.getvalue()


async def test_pdf_with_text_is_parsed_locally(store, tmp_path):
    imp = make_importer(store, tmp_path)
    d = await imp.from_pdf(text_pdf(["Pfannkuchen fuer 4 Personen", "Zutaten:", "200 g Mehl", "3 Eier"]))
    assert d.name.startswith("Pfannkuchen") and not imp.extract.calls
    assert not list((tmp_path / "inbox").iterdir())  # the file is gone


async def test_pdf_scan_goes_through_vision_and_is_capped(store, tmp_path):
    imp = make_importer(store, tmp_path)
    d = await imp.from_pdf(scan_pdf(6))
    prompt, images = imp.extract.calls[0]
    assert d.name == "Apfelkuchen" and 1 <= len(images) <= 4
    assert not list((tmp_path / "inbox").iterdir())
    with pytest.raises(ValueError):
        await imp.from_pdf(b"not a pdf")
    assert not list((tmp_path / "inbox").iterdir())


async def test_multi_image_is_one_draft(store, tmp_path):
    imp = make_importer(store, tmp_path)
    buf = io.BytesIO()
    Image.new("RGB", (16, 16), "white").save(buf, "PNG")
    await imp.from_photos([buf.getvalue()] * 4)
    assert len(imp.extract.calls) == 1 and len(imp.extract.calls[0][1]) == 4
    with pytest.raises(ValueError):
        await imp.from_photos([buf.getvalue()] * 5)


async def test_api_pdf_endpoint_and_size_cap(api, monkeypatch):
    c, auth, svc = api
    url = "/api/v1/kitchen/recipe-drafts/pdf"
    r = await c.post(url, headers=auth, files=[("file", ("r.pdf", scan_pdf(), "application/pdf"))])
    assert r.status_code == 200 and r.json()["draft"]["origin"] == "pdf"
    r = await c.post(url, headers=auth, files=[("file", ("r.pdf", b"hello", "application/pdf"))])
    assert r.status_code == 400
    monkeypatch.setattr("personal_claude_assistant.kitchen.api.STOCKTAKE_MAX_BYTES", 1000)
    r = await c.post(url, headers=auth, files=[("file", ("r.pdf", b"%PDF" + b"x" * 5000, "application/pdf"))])
    assert r.status_code == 413
