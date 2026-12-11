"""Vault: the server keeps ciphertext + names only, Jarvis's tools refuse to open items, no decryption code
exists server-side, backups copy ciphertext only, and the browser page (vault.js) decrypts the shared test
vector that the Android unit test also uses."""

from __future__ import annotations

import base64
import json
import logging
import re
import shutil
import subprocess
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from fastapi import APIRouter, FastAPI, HTTPException, Request
from fastapi.testclient import TestClient

from personal_claude_assistant.app_api.devices import DeviceStore
from personal_claude_assistant.backup.service import BackupService
from personal_claude_assistant.config import BackupConfig, LibraryConfig, Settings
from personal_claude_assistant.core.feature import ApiDeps
from personal_claude_assistant.library.store import LibraryStore
from personal_claude_assistant.library.vault import REFUSAL, VaultError, VaultStore, is_vault_ref
from personal_claude_assistant.library.vault_feature import VaultFeature
from personal_claude_assistant.tools.files import SendRoots
from personal_claude_assistant.tools.library import library_tools

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src" / "personal_claude_assistant"
VECTOR = json.loads((ROOT / "docs" / "vault-test-vector.json").read_text())
VAULT_JS = SRC / "dashboard" / "static" / "vault.js"
PLAINTEXT = VECTOR["plaintext"]


def b64(n: int, fill: int = 7) -> str:
    return base64.b64encode(bytes([fill]) * n).decode()


def item_body(name: str = "github-recovery-codes.txt", **kw) -> dict:
    """The vector's ciphertext as an upload (the server can't tell; it never decrypts)."""
    return {
        "name": name,
        "mime": "text/plain",
        "size": len(PLAINTEXT),
        "kdf": VECTOR["kdf"],
        "nonce": VECTOR["nonce"],
        "data": VECTOR["ciphertext"],
        **kw,
    }


HIDE = {"hidden": True, "name_nonce": VECTOR["name_nonce"], "name_ct": VECTOR["name_ct"]}
ID1 = VECTOR["id"]
ID2 = "ab" * 16


@pytest.fixture
def lib(tmp_path):
    store = LibraryStore(tmp_path / "state.db", tmp_path / "library")
    store.vault = VaultStore(tmp_path / "vault")
    return store


# ---- store ------------------------------------------------------------------------------------


def test_store_keeps_ciphertext_and_names_only(lib, tmp_path):
    vault = lib.vault
    item, created = vault.put(ID1, item_body())
    assert created and item.name == "github-recovery-codes.txt" and not item.hidden
    hidden, _ = vault.put(ID2, item_body(**HIDE))
    assert hidden.name == "" and hidden.label == "Hidden item"
    assert vault.blob(ID1) == base64.b64decode(VECTOR["ciphertext"])
    # no plaintext anywhere on disk (db, blobs, WAL), and the hidden name is not stored in clear
    for p in (tmp_path / "vault").rglob("*"):
        if p.is_file():
            raw = p.read_bytes()
            assert b"recovery codes\n" not in raw and b"1a2b3-4c5d6" not in raw
    assert all("github" not in json.dumps(i.as_dict()) for i in vault.list() if i.hidden)
    # the library table knows nothing about vault items
    assert lib.list() == [] and lib.find("github") == []


def test_store_validates(lib):
    vault = lib.vault
    with pytest.raises(VaultError):
        vault.put("../x", item_body())
    with pytest.raises(VaultError):
        vault.put(ID1, item_body(kdf={**VECTOR["kdf"], "iterations": 1000}))
    with pytest.raises(VaultError):
        vault.put(ID1, item_body(nonce=b64(8)))
    with pytest.raises(VaultError):
        vault.put(ID1, item_body(name="a/b"))
    with pytest.raises(VaultError):
        vault.put(ID1, item_body(hidden=True))  # hidden without an encrypted name
    with pytest.raises(VaultError):
        vault.set_config({"kdf": VECTOR["kdf"], "check_nonce": b64(12), "check_ct": b64(4)})
    small = VaultStore(lib.root.parent / "v2", max_bytes=10)
    with pytest.raises(VaultError):
        small.put(ID1, item_body())


def test_rename_and_delete(lib):
    vault = lib.vault
    vault.put(ID1, item_body())
    assert vault.rename(ID1, {"name": "codes.txt"}).name == "codes.txt"
    h = vault.rename(ID1, {"hidden": True, "name_nonce": VECTOR["name_nonce"], "name_ct": VECTOR["name_ct"]})
    assert h.hidden and h.name == ""
    path = vault.blob_path(h)
    assert vault.delete(ID1) and not path.exists() and vault.get(ID1) is None
    assert not vault.delete(ID1)


def test_logs_never_carry_names(lib, caplog):
    caplog.set_level(logging.DEBUG)
    lib.vault.put(ID1, item_body(name="very-secret-name.txt"))
    lib.vault.rename(ID1, {"name": "other-secret-name.txt"})
    lib.vault.delete(ID1)
    assert "secret-name" not in caplog.text and PLAINTEXT not in caplog.text


# ---- Jarvis's tools ----------------------------------------------------------------------------


def text(res) -> str:
    return res["content"][0]["text"]


async def test_tools_list_names_and_refuse_contents(lib, tmp_path):
    lib.vault.put(ID1, item_body())
    lib.vault.put(ID2, item_body("x", **HIDE))
    h = {t.name: t.handler for t in library_tools(lib, tmp_path / "inbox")}
    listed = text(await h["file_list"]({}))
    assert "🔒" in listed and "github-recovery-codes.txt" in listed and "Hidden item" in listed
    assert "vault 2" in listed
    found = text(await h["file_find"]({"query": "github"}))
    assert "🔒" in found and "github-recovery-codes.txt" in found and "Hidden item" not in found
    assert "Hidden item" in text(await h["file_list"]({"category": "vault"}))
    ref = f"vault:{ID1[:8]}"
    outputs = [
        text(await h["file_read"]({"id": ref})),
        text(await h["file_info"]({"id": ref})),
        text(await h["file_update"]({"id": ref, "title": "x"})),
        text(await h["file_delete"]({"id": ref})),
        text(await h["file_read"]({"category": "vault", "name": "github-recovery-codes.txt"})),
        text(await h["file_read"]({"category": "documents", "name": "github-recovery-codes.txt"})),
    ]
    for out in outputs:
        assert out == REFUSAL
    every = listed + found + "".join(outputs)
    assert PLAINTEXT not in every and VECTOR["ciphertext"] not in every and "1a2b3" not in every
    assert lib.vault.get(ID1) is not None  # nothing was deleted


def test_send_file_refuses_vault_and_blobs(lib, tmp_path):
    item, _ = lib.vault.put(ID1, item_body())
    roots = SendRoots(tmp_path, lib, None, {}, extensions=("txt", "vblob", "md"))
    for ref in (f"vault:{ID1[:8]}", "🔒 github-recovery-codes.txt"):
        with pytest.raises(Exception, match="vault"):
            roots.locate(ref)
    with pytest.raises(Exception, match="not found"):
        roots.locate(str(lib.vault.blob_path(item)))  # outside every allowed root


def test_is_vault_ref():
    assert is_vault_ref("vault:abc") and is_vault_ref("🔒 x") and is_vault_ref("Vault")
    assert not is_vault_ref("12") and not is_vault_ref("#3") and not is_vault_ref(None)


# ---- no decryption code server-side ---------------------------------------------------------------

_CRYPTO = re.compile(
    r"\bAESGCM\b|cryptography\.hazmat|\bCipher\(|\bdecrypt\(|pbkdf2_hmac|Crypto\.Cipher|nacl\.|\bFernet\b"
)


def test_no_decrypt_code_server_side():
    """The server holds no key and no way to decrypt: no Python module touching the vault uses crypto."""
    offenders = []
    for p in SRC.rglob("*.py"):
        body = p.read_text(encoding="utf-8")
        if "vault" in body.lower() and _CRYPTO.search(body):
            offenders.append(str(p.relative_to(SRC)))
    assert offenders == []
    vault_src = "".join((SRC / "library" / n).read_text() for n in ("vault.py", "vault_feature.py"))
    assert "import hashlib" not in vault_src and "cryptography" not in vault_src


# ---- phone API -------------------------------------------------------------------------------------


def _router(feat, devices):
    async def auth(request: Request):
        dev = devices.authenticate(request.headers.get("Authorization", "")[7:])
        if dev is None:
            raise HTTPException(401)
        return dev

    router = APIRouter(prefix="/api/v1")
    feat.api_routes(router, ApiDeps(auth=auth))
    return router


async def test_api_round_trip(lib, tmp_path):
    feat = VaultFeature()
    assert feat.enabled(LibraryConfig()) and not feat.enabled(LibraryConfig(vault=False))
    assert feat.build(SimpleNamespace(get=lambda n: lib), LibraryConfig()) is lib.vault
    devices = DeviceStore(tmp_path / "d.db")
    code, _ = devices.new_code("u")
    token, _ = devices.redeem(code, "phone")
    app = FastAPI()
    app.include_router(_router(feat, devices))
    h = {"Authorization": f"Bearer {token}"}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        assert (await c.get("/api/v1/vault")).status_code == 401
        assert (await c.get("/api/v1/vault", headers=h)).json() == {"config": None, "items": []}
        cfg = {"kdf": VECTOR["kdf"], "check_nonce": VECTOR["check_nonce"], "check_ct": VECTOR["check_ct"]}
        r = await c.put("/api/v1/vault/config", json=cfg, headers=h)
        assert r.status_code == 200 and r.json()["config"]["kdf"]["iterations"] == 600_000
        r = await c.put(f"/api/v1/vault/items/{ID1}", json=item_body(), headers=h)
        assert r.status_code == 200 and r.json()["created"] and "data" not in r.json()["item"]
        r = await c.put(f"/api/v1/vault/items/{ID2}", json=item_body(nonce="x"), headers=h)
        assert r.status_code == 400
        idx = (await c.get("/api/v1/vault", headers=h)).json()
        assert [i["name"] for i in idx["items"]] == ["github-recovery-codes.txt"]
        blob = await c.get(f"/api/v1/vault/items/{ID1}/blob", headers=h)
        assert blob.content == base64.b64decode(VECTOR["ciphertext"])
        assert "no-store" in blob.headers["cache-control"]
        r = await c.patch(f"/api/v1/vault/items/{ID1}", json={"name": "codes.txt"}, headers=h)
        assert r.json()["item"]["name"] == "codes.txt"
        assert (await c.patch(f"/api/v1/vault/items/{ID2}", json={"name": "x"}, headers=h)).status_code == 404
        assert (await c.delete(f"/api/v1/vault/items/{ID1}", headers=h)).status_code == 200
        assert (await c.get(f"/api/v1/vault/items/{ID1}/blob", headers=h)).status_code == 404
    assert not (tmp_path / "inbox").exists()  # never through media intake


# ---- dashboard page ----------------------------------------------------------------------------------


def test_dashboard_vault_page(lib, tmp_path):
    from personal_claude_assistant.core.sessions import SessionStore
    from personal_claude_assistant.dashboard.app import create_app
    from personal_claude_assistant.dashboard.context import DashboardContext
    from personal_claude_assistant.dashboard.health import LogBuffer
    from personal_claude_assistant.delegation.store import JobStore
    from personal_claude_assistant.todos.store import TodoStore
    from personal_claude_assistant.usage.events import UsageStore

    lib.vault.put(ID1, item_body())
    db = tmp_path / "state.db"
    ctx = DashboardContext(
        settings=Settings(data_dir=tmp_path), usage_store=UsageStore(db), job_store=JobStore(db), registry={},
        todo_store=TodoStore(db), session_store=SessionStore(db), health=LogBuffer(), token="tok",
        started_at=datetime.now().astimezone(), library=lib,
    )  # fmt: skip
    with TestClient(create_app(ctx)) as c:
        assert c.get("/vault/index.json", follow_redirects=False).status_code in (303, 401)
        assert c.get("/login", params={"token": "tok"}, follow_redirects=False).status_code == 303
        page = c.get("/vault")
        assert page.status_code == 200 and "/static/vault.js" in page.text
        assert "script-src 'self'" in page.headers["content-security-policy"]
        idx = c.get("/vault/index.json").json()
        assert idx["items"][0]["name"] == "github-recovery-codes.txt"
        assert c.get(f"/vault/items/{ID1}/blob").content == base64.b64decode(VECTOR["ciphertext"])
        assert "1a2b3" not in c.get("/files").text


# ---- backup copies ciphertext only ----------------------------------------------------------------------


def test_backup_copies_ciphertext_only(tmp_path):
    data = tmp_path / "data"
    vault = VaultStore(data / "vault")
    vault.put(ID1, item_body())
    svc = BackupService(BackupConfig(), [("data", data)], tmp_path / "bk", data / "backup_state.json", data)
    day = svc.backup()
    blobs = list(day.rglob("*.vblob"))
    assert len(blobs) == 1 and blobs[0].read_bytes() == base64.b64decode(VECTOR["ciphertext"])
    assert (day / "data" / "vault" / "vault.db").exists()
    for p in day.rglob("*"):
        if p.is_file():
            assert b"1a2b3-4c5d6" not in p.read_bytes()


# ---- browser decryption: the shared test vector -----------------------------------------------------------


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_browser_js_decrypts_shared_vector(tmp_path):
    """vault.js (the /vault page's WebCrypto code) under Node decrypts the vector the Kotlin test uses."""
    script = tmp_path / "check.js"
    script.write_text(
        """
const V = require(process.argv[2]);
const v = require(process.argv[3]);
(async () => {
  const key = await V.deriveKey(v.passphrase, v.kdf);
  const ok = await V.checkPassphrase(key, v);
  const pt = await V.decrypt(key, v.nonce, V.b64decode(v.ciphertext), V.aad.item(v.id));
  const name = await V.itemName(key, {hidden: true, id: v.id, name_nonce: v.name_nonce, name_ct: v.name_ct});
  const wrong = await V.deriveKey("wrong", v.kdf);
  const bad = await V.checkPassphrase(wrong, v);
  const plain = new TextEncoder().encode(v.plaintext);
  const re = await V.encrypt(key, V.b64decode(v.nonce), plain, V.aad.item(v.id));
  const same = V.b64encode(re) === v.ciphertext;
  console.log(JSON.stringify({ok, bad, pt: new TextDecoder().decode(pt), name, same}));
})();
"""
    )
    out = subprocess.run(
        ["node", str(script), str(VAULT_JS), str(ROOT / "docs" / "vault-test-vector.json")],
        capture_output=True, text=True, timeout=60, check=True,
    )  # fmt: skip
    got = json.loads(out.stdout)
    assert got == {"ok": True, "bad": False, "pt": PLAINTEXT, "name": VECTOR["name"], "same": True}


def test_vault_feature_tells_jarvis_about_itself():
    from personal_claude_assistant.library.vault_feature import VaultFeature

    text = VaultFeature().prompt() or ""
    assert "vault" in text.lower() and "never open" in text and "Tools → " in text
    assert "vault_list" in text and "/vault" in text


CFG = {"kdf": VECTOR["kdf"], "check_nonce": VECTOR["check_nonce"], "check_ct": VECTOR["check_ct"]}


def _feature(lib) -> VaultFeature:
    feat = VaultFeature()
    feat.store = lib.vault
    return feat


async def test_vault_list_tool_names_only(lib):
    from personal_claude_assistant.library.vault_feature import vault_list_text

    feat = _feature(lib)
    _server, names = feat.mcp_servers()["vault"]
    assert names == ["mcp__vault__vault_list"]
    assert "isn't set up" in vault_list_text(lib.vault)
    lib.vault.set_config(CFG)
    empty = vault_list_text(lib.vault)
    assert "empty" in empty and "in den Tresor" in empty
    lib.vault.put(ID1, item_body())
    lib.vault.put(ID2, item_body("secret-name.txt", **HIDE))
    out = vault_list_text(lib.vault)
    assert out.startswith("Vault: 2 items") and "github-recovery-codes.txt" in out and "Hidden item" in out
    assert "🔒" in out and f" · {len(PLAINTEXT)} B · " in out and "secret-name" not in out
    assert PLAINTEXT not in out and VECTOR["ciphertext"] not in out and ID1[:8] not in out
    hit = vault_list_text(lib.vault, "github")
    assert "1 matching" in hit and "Hidden item" not in hit
    assert "No vault item" in vault_list_text(lib.vault, "nothing-like-this")


async def test_vault_read_still_refused(lib, tmp_path):
    lib.vault.set_config(CFG)
    lib.vault.put(ID1, item_body())
    h = {t.name: t.handler for t in library_tools(lib, tmp_path / "inbox")}
    assert text(await h["file_read"]({"id": f"vault:{ID1[:8]}"})) == REFUSAL
    assert text(await h["file_read"]({"name": "github-recovery-codes.txt"})) == REFUSAL
    assert "🔒" in text(await h["file_find"]({"query": "recovery"}))


async def test_vault_command(lib):
    cmd = _feature(lib).commands()["vault"]
    msg = SimpleNamespace(channel="app", chat_id="c1", text="/vault")
    before = await cmd(msg, "")
    assert "isn't set up" in before and "To vault" in before
    lib.vault.set_config(CFG)
    lib.vault.put(ID1, item_body())
    after = await cmd(msg, "")
    assert "set up, 1 item " in after and "Tools → 🔒 Vault" in after and "github" not in after
    assert VaultFeature().commands() == {} and VaultFeature().mcp_servers() == {}
