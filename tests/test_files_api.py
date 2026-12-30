"""Unified Files library: one listing over library files, scanned letters, receipts, contracts and the vault
(locked), local FTS search, actions with undo, the ask-about-this-file turn and the Jarvis tools (propose ->
confirm -> undo). Fakes only, nothing leaves the temp dir."""

import json
from datetime import date, datetime
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from fakes import Clock, FakeNotify
from fastapi import APIRouter, FastAPI, HTTPException, Request
from PIL import Image

from personal_claude_assistant.app_api.devices import DeviceStore
from personal_claude_assistant.config import LibraryConfig
from personal_claude_assistant.contracts.store import Contract, ContractStore
from personal_claude_assistant.core import actions as act
from personal_claude_assistant.core.autonomy import Policy, get_kind, unregister_kind
from personal_claude_assistant.core.autonomy_service import Autonomy, set_autonomy
from personal_claude_assistant.core.donelog import DoneLog
from personal_claude_assistant.core.feature import ApiDeps, FeatureContext
from personal_claude_assistant.library.files import FilesError, FilesService, parse_id
from personal_claude_assistant.library.files_feature import (
    MANAGE,
    VAULT_REMOVE,
    FilesFeature,
    register_kinds,
)
from personal_claude_assistant.library.store import LibraryStore
from personal_claude_assistant.library.vault import VaultStore
from personal_claude_assistant.lidl.parse import Item, Receipt
from personal_claude_assistant.lidl.store import LidlStore
from personal_claude_assistant.paperwork.schema import Deadline, Fields
from personal_claude_assistant.paperwork.store import PaperworkStore

TODAY = date(2026, 12, 11)
NOW = datetime(2026, 12, 11, 10, 0)
VECTOR = json.loads((Path(__file__).resolve().parents[1] / "docs" / "vault-test-vector.json").read_text())
VID = f"vault:{'ab' * 16}"


def pdf(path, text="hello"):
    path.write_bytes(b"%PDF-1.4 " + text.encode())
    return path


@pytest.fixture
def env(tmp_path):
    lib = LibraryStore(tmp_path / "state.db", tmp_path / "library")
    lib.vault = VaultStore(tmp_path / "vault")
    lib.vault.set_config(
        {"kdf": VECTOR["kdf"], "check_nonce": VECTOR["check_nonce"], "check_ct": VECTOR["check_ct"]}
    )
    lib.vault.put(
        "ab" * 16,
        {"name": "recovery-codes.txt", "mime": "text/plain", "size": 10, "kdf": VECTOR["kdf"],
         "nonce": VECTOR["nonce"], "data": VECTOR["ciphertext"]},
    )  # fmt: skip
    paper = SimpleNamespace(store=PaperworkStore(tmp_path / "paperwork.db"))
    contracts = SimpleNamespace(store=ContractStore(tmp_path / "contracts.db"))
    lidl_store = LidlStore(tmp_path / "lidl.db")
    lidl_store.add(Receipt("r1", "2026-12-01", "Lidl", 1234, [Item("Oat milk", 1.0, None, 129)]))
    svc = FilesService(
        lib, tmp_path, paper, contracts, SimpleNamespace(store=lidl_store), today=lambda: TODAY
    )
    src = tmp_path / "src"
    src.mkdir()
    entry, _ = lib.save(
        pdf(src / "scan.pdf", "dear alex"), "Insurer letter", "paperwork", ["insurance"], "Premium"
    )
    f = Fields(
        "Insurer", "insurance", "2026-12-01", [Deadline("2026-12-20", "pay premium")], 40.0, summary="Pay"
    )
    letter = paper.store.add_letter(f, entry.path, entry.id, NOW)
    doc, _ = lib.save(pdf(src / "tax.pdf", "x"), "Tax return 2025", "documents", ["tax"])
    (src / "r.md").write_text("# Quarterly\nzebra migration findings")
    rep, _ = lib.save(src / "r.md", "Zebra report", "reports")
    Image.new("RGB", (40, 20), "red").save(src / "p.png")
    photo, _ = lib.save(src / "p.png", "Holiday", "photos")
    contract = contracts.store.insert(
        Contract(0, "Phone plan", provider="Telco", doc=f"paperwork:{letter.id}"), NOW
    )
    return SimpleNamespace(lib=lib, svc=svc, entry=entry, doc=doc, rep=rep, photo=photo, contract=contract)


def by_id(res):
    return {i["id"]: i for i in res["items"]}


def test_listing_spans_all_sources(env):
    res = env.svc.list(limit=100)
    items = by_id(res)
    assert res["total"] == 6
    letter = items[f"lib:{env.entry.id}"]
    assert letter["kind"] == "Contracts" and letter["sender"] == "Telco"  # the contract links this letter
    assert letter["needs_attention"].startswith("Deadline 2026-12-20")
    assert items["receipt:r1"]["kind"] == "Receipts" and not items["receipt:r1"]["has_file"]
    assert items["receipt:r1"]["download_url"] is None
    v = items[VID]
    assert v["locked"] and v["kind"] == "Vault" and v["download_url"] is None and v["thumbnail_url"] is None
    assert items[f"lib:{env.rep.id}"]["needs_attention"] == "Unread report"
    assert items[f"lib:{env.photo.id}"]["thumbnail_url"].endswith("/thumbnail")


def test_filters_sort_paging_and_facets(env):
    assert env.svc.list(kind="receipts")["total"] == 1
    assert env.svc.list(sender="telco")["total"] == 1
    assert env.svc.list(tag="tax")["total"] == 1
    assert env.svc.list(year=2026)["total"] >= 1
    titles = [i["title"] for i in env.svc.list(sort="title", limit=100)["items"]]
    assert titles == sorted(titles, key=str.lower)
    page = env.svc.list(sort="size", limit=2, offset=1)
    assert len(page["items"]) == 2 and page["offset"] == 1
    with pytest.raises(FilesError):
        env.svc.list(sort="nope")
    fac = env.svc.facets()
    kinds = {k["name"]: k["count"] for k in fac["kinds"]}
    assert kinds["Vault"] == 1 and kinds["Receipts"] == 1
    assert {"name": "Telco", "count": 1} in fac["senders"]


def test_fts_searches_file_text_and_is_incremental(env):
    hit = env.svc.list(q="zebra")["items"]
    assert [i["id"] for i in hit] == [f"lib:{env.rep.id}"] and "zebra" in hit[0]["snippet"]
    assert env.svc.list(q="oat")["items"][0]["id"] == "receipt:r1"  # receipt item names
    assert env.svc.list(q="recovery")["items"][0]["locked"]  # vault: name only
    assert env.svc.refresh_index() == 0  # nothing changed
    env.lib.update(env.rep.id, title="Giraffe report")
    assert env.svc.refresh_index() == 1
    assert env.svc.list(q="giraffe")["total"] == 1 and env.svc.list(q="quarterly")["total"] == 1
    env.lib.delete(env.rep.id)
    assert env.svc.list(q="zebra")["total"] == 0


def test_recents_attention_storage_seen(env):
    assert len(env.svc.recents(3)) == 3
    ids = {i["id"] for i in env.svc.attention()}
    assert f"lib:{env.rep.id}" in ids and f"lib:{env.entry.id}" in ids
    env.svc.seen(f"lib:{env.rep.id}")
    assert f"lib:{env.rep.id}" not in {i["id"] for i in env.svc.attention()}
    st = env.svc.storage()
    assert st["total_bytes"] > 0 and any(k["kind"] == "Vault" for k in st["kinds"])
    assert st["trash"] == {"bytes": 0, "count": 0}


def test_actions_trash_undo_and_refusals(env):
    svc, did = env.svc, f"lib:{env.doc.id}"
    assert svc.rename(did, "Tax 2025") == {"op": "rename", "id": did, "title": "Tax return 2025"}
    assert svc.move(did, kind="Receipts")["category"] == "documents"
    assert svc.get(did).kind == "Receipts"
    svc.apply("category", id=did, category="documents")
    assert svc.get(did).kind == "Documents"
    assert svc.retag(did, ["a", "b"])["tags"] == ["tax"]
    assert svc.delete(did) == {"op": "restore", "id": did}
    assert svc.storage()["trash"]["count"] == 1 and svc.trash()[0]["title"] == "Tax 2025"
    with pytest.raises(FilesError):
        svc.get(did)
    svc.apply("restore", id=did)
    assert svc.get(did).title == "Tax 2025" and svc.path_of(did)[1].is_file()
    svc.delete(did)
    assert svc.empty_trash() == 1 and svc.trash() == []
    with pytest.raises(FilesError, match="Lidl"):
        svc.rename("receipt:r1", "x")
    with pytest.raises(FilesError, match="Paperwork"):
        svc.move(f"lib:{env.entry.id}", kind="Documents")
    with pytest.raises(FilesError):
        svc.move(VID, kind="Documents")
    with pytest.raises(FilesError, match="encrypted"):
        svc.path_of(VID)
    with pytest.raises(FilesError):
        svc.move(f"lib:{env.photo.id}", kind="Vault")


def test_vault_rename_and_delete_by_name_only(env):
    assert env.svc.get("vault:abababab").id == VID  # short ref from chat lines
    assert env.svc.rename(VID, "codes.txt")["title"] == "recovery-codes.txt"
    assert env.svc.delete(VID) is None and env.lib.vault.list() == []


def test_thumbnail_for_image_and_none_for_text(env):
    t = env.svc.thumbnail(f"lib:{env.photo.id}")
    assert t is not None and Image.open(t).size[0] <= 320
    assert env.svc.thumbnail(f"lib:{env.photo.id}") == t  # cached
    assert env.svc.thumbnail(f"lib:{env.rep.id}") is None


def test_parse_id():
    assert parse_id("#12") == ("lib", "12") and parse_id("receipt:x") == ("receipt", "x")
    with pytest.raises(FilesError):
        parse_id("zzz")


# ---- phone API -------------------------------------------------------------------------------------


class FakeApp:
    ready = True

    def __init__(self):
        self.sent = []

    async def incoming(self, user, text, cid, atts=None):
        self.sent.append((user, text, atts))
        return {"id": "1", "role": "user", "text": text}


@pytest.fixture
async def client(env, tmp_path):
    feat = FilesFeature()
    feat.build(
        FeatureContext(settings=None, channels={}, data_dir=tmp_path, services={"library": env.lib}),
        LibraryConfig(),
    )
    feat.svc = env.svc
    devices = DeviceStore(tmp_path / "d.db")
    code, _ = devices.new_code("u")
    token, _ = devices.redeem(code, "phone")

    async def auth(request: Request):
        dev = devices.authenticate(request.headers.get("Authorization", "")[7:])
        if dev is None:
            raise HTTPException(401)
        return dev

    router = APIRouter(prefix="/api/v1")
    chat = FakeApp()
    feat.api_routes(router, ApiDeps(auth=auth, channel=chat))
    app = FastAPI()
    app.include_router(router)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(
        transport=transport, base_url="http://t", headers={"Authorization": f"Bearer {token}"}
    ) as c:
        c.chat = chat
        c.anon = httpx.AsyncClient(transport=transport, base_url="http://t")
        yield c


async def test_api_read_endpoints(client, env):
    assert (await client.anon.get("/api/v1/library")).status_code == 401
    assert (await client.get("/api/v1/library", params={"kind": "Receipts"})).json()["total"] == 1
    assert (await client.get("/api/v1/library/facets")).json()["total"] == 6
    assert len((await client.get("/api/v1/library/recents", params={"limit": 2})).json()["items"]) == 2
    assert (await client.get("/api/v1/library/attention")).json()["items"]
    assert (await client.get("/api/v1/library/search", params={"q": "zebra"})).json()["total"] == 1
    assert (await client.get("/api/v1/library/storage")).json()["total_bytes"] > 0
    assert (await client.get(f"/api/v1/library/lib:{env.doc.id}")).json()["title"] == "Tax return 2025"
    d = await client.get(f"/api/v1/library/lib:{env.photo.id}/download")
    assert d.status_code == 200 and d.headers["content-type"] == "image/png"
    thumb = await client.get(f"/api/v1/library/lib:{env.photo.id}/thumbnail")
    assert thumb.headers["content-type"] == "image/jpeg"
    assert (await client.get(f"/api/v1/library/{VID}/download")).status_code == 400
    assert (await client.get("/api/v1/library/receipt:r1/download")).status_code == 404
    assert (await client.get("/api/v1/library/lib:9999")).status_code == 404


async def test_api_actions_and_undo(client, env):
    base = f"/api/v1/library/lib:{env.doc.id}"
    body = (await client.patch(base, json={"title": "New", "tags": ["z"], "kind": "Photos"})).json()
    assert body["item"]["title"] == "New" and body["item"]["kind"] == "Photos"
    assert body["undo"] == {"title": "Tax return 2025", "tags": ["tax"], "category": "documents"}
    assert (await client.patch(base, json=body["undo"])).json()["item"]["kind"] == "Documents"
    assert (await client.patch(base, json={})).status_code == 400
    d = (await client.delete(base)).json()
    assert d["permanent"] is False and d["undo"] == {"restore": f"lib:{env.doc.id}"}
    assert [i["id"] for i in (await client.get("/api/v1/library/trash")).json()["items"]] == [
        f"lib:{env.doc.id}"
    ]
    assert (await client.post(f"{base}/restore")).json()["item"]["title"] == "Tax return 2025"
    await client.delete(base)
    assert (await client.post("/api/v1/library/trash/empty")).json()["removed"] == 1
    assert (await client.patch("/api/v1/library/receipt:r1", json={"title": "x"})).status_code == 400


async def test_api_ask_attaches_only_that_file(client, env, tmp_path):
    r = await client.post(f"/api/v1/library/lib:{env.doc.id}/ask", json={"text": "What is this?"})
    assert r.status_code == 200
    ((_, text, atts),) = client.chat.sent
    assert text == "What is this?" and len(atts) == 1 and atts[0].filename.endswith(".pdf")
    assert atts[0].path.startswith(str(tmp_path / "inbox"))
    assert (await client.post(f"/api/v1/library/{VID}/ask", json={})).status_code == 400
    assert len(client.chat.sent) == 1


# ---- Jarvis tools + autonomy -------------------------------------------------------------------------


@pytest.fixture
def auto(env):
    act.set_registry(act.ActionRegistry(clock=Clock()))
    a = Autonomy(Policy(), DoneLog(clock=Clock()), FakeNotify())
    set_autonomy(a)
    register_kinds(env.svc)
    yield a
    set_autonomy(None)
    act.set_registry(None)
    for k in (MANAGE, VAULT_REMOVE):
        unregister_kind(k)


def test_kinds_ask_only_and_reversible(auto):
    k = get_kind(MANAGE)
    assert k.reversible and k.cap == "ask" and k.default_level == "ask"
    v = get_kind(VAULT_REMOVE)
    assert not v.reversible and v.cap == "ask"


async def test_propose_confirm_and_undo_rename(auto, env):
    did = f"lib:{env.doc.id}"
    out = await auto.propose(MANAGE, {"op": "rename", "id": did, "title": "Renamed"}, title="Rename")
    assert out.state == "pending" and env.svc.get(did).title == "Tax return 2025"  # nothing yet
    assert await auto.approve(out.id) == "done"
    assert env.svc.get(did).title == "Renamed"
    assert await auto.undo(out.id) == "undone"
    assert env.svc.get(did).title == "Tax return 2025"


async def test_delete_proposal_undo_restores(auto, env):
    did = f"lib:{env.doc.id}"
    out = await auto.propose(MANAGE, {"op": "delete", "id": did}, title="Trash")
    await auto.approve(out.id)
    assert env.svc.trash()
    await auto.undo(out.id)
    assert env.svc.get(did) and not env.svc.trash()


async def test_vault_remove_needs_confirm(auto, env):
    out = await auto.propose(VAULT_REMOVE, {"id": VID}, title="Remove")
    assert out.state == "pending" and env.lib.vault.list()
    assert await auto.approve(out.id) == "done" and env.lib.vault.list() == []


def test_feature_wiring_and_tools(env, tmp_path):
    feat = FilesFeature()
    assert feat.enabled(LibraryConfig()) and not feat.enabled(LibraryConfig(enabled=False))
    ctx = FeatureContext(settings=None, channels={}, data_dir=tmp_path, services={})
    assert feat.build(ctx, LibraryConfig()) is None
    ctx.services["library"] = env.lib
    assert feat.build(ctx, LibraryConfig()) is feat.svc
    assert {t.name for t in feat.chat_tools()} == {f"files_{n}" for n in ("find", "rename", "move", "delete")}
    assert "files" not in feat.mcp_servers()  # they ride on the per-turn server (test_tool_servers.py)
    assert "vault" in feat.prompt().lower()


async def test_chat_tools_only_propose_even_when_the_level_is_raised(auto, env):
    """Called from chat nothing changes before the user confirms, whatever level somebody set."""
    feat = FilesFeature()
    feat.svc = env.svc
    tools = {t.name: t.handler for t in feat.chat_tools()}
    did = f"lib:{env.doc.id}"
    before = env.svc.get(did)
    for kind in (MANAGE, VAULT_REMOVE):
        auto.policy.levels[kind] = "silent"
    calls = [
        ("files_rename", {"id": did, "title": "Renamed"}),
        ("files_move", {"id": did, "kind": "Reports"}),
        ("files_delete", {"id": did}),
        ("files_delete", {"id": VID}),
    ]
    for name, args in calls:
        text = (await tools[name](args))["content"][0]["text"]
        assert "Nothing has changed yet" in text, name
    assert env.svc.get(did) == before and not env.svc.trash() and env.lib.vault.list()

    moved = await tools["files_move"]({"id": VID, "kind": "Reports"})
    assert "can't be moved" in moved["content"][0]["text"]
    set_autonomy(None)  # without the confirm step the tools refuse
    assert "it is off" in (await tools["files_delete"]({"id": did}))["content"][0]["text"]
    assert env.svc.get(did) == before
