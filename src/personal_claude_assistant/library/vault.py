"""Vault: end-to-end encrypted files. The phone (or the browser page) encrypts; this side stores ciphertext
blobs and metadata only and holds no key and no decryption code (see docs/vault.md).

Layout: `<data_dir>/vault/vault.db` (tables `vault_config`, `vault_items`) and
`<data_dir>/vault/blobs/<id>.vblob` (AES-256-GCM ciphertext + tag, exactly as the client sent it). Names
are plaintext unless the item is "hidden" (then only the client-encrypted name is stored and Jarvis sees
"Hidden item")."""

from __future__ import annotations

import base64
import binascii
import logging
import re
import sqlite3
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ..util.db import connect as locked_connect

log = logging.getLogger(__name__)

FORMAT = 1
KDF = "pbkdf2-sha256"
MIN_ITERATIONS = 600_000
MAX_ITERATIONS = 10_000_000
SALT_BYTES = 16
NONCE_BYTES = 12
TAG_BYTES = 16
BLOB_SUFFIX = ".vblob"
MAX_NAME = 200
HIDDEN_NAME = "Hidden item"
REFUSAL = "This file is in the vault; only you can open it in the app."
MARK = "🔒"
_ID = re.compile(r"^[0-9a-f]{32}$")
_MIME = re.compile(r"^[a-z0-9.+-]+/[a-z0-9.+-]+$")


class VaultError(ValueError):
    """Bad request to the vault (message is safe to show)."""


def is_vault_ref(ref: Any) -> bool:
    """A reference to a vault item as Jarvis sees one ("vault:<id>", "🔒 ...", "vault/...")."""
    s = str(ref or "").strip().lower()
    return s.startswith(("vault", MARK))


def _b64(value: Any, n: int | None = None, what: str = "value") -> bytes:
    if not isinstance(value, str):
        raise VaultError(f"{what}: base64 string required")
    try:
        raw = base64.b64decode(value, validate=True)
    except (binascii.Error, ValueError):
        raise VaultError(f"{what}: invalid base64") from None
    if n is not None and len(raw) != n:
        raise VaultError(f"{what}: expected {n} bytes")
    return raw


def check_id(item_id: str) -> str:
    if not isinstance(item_id, str) or not _ID.match(item_id):
        raise VaultError("id: 32 lowercase hex characters")
    return item_id


def check_kdf(kdf: Any) -> dict[str, Any]:
    """{kdf, iterations, salt} as the client derived its key (validated, normalised)."""
    if not isinstance(kdf, dict) or kdf.get("kdf") != KDF:
        raise VaultError(f"kdf: only {KDF} is supported")
    it = kdf.get("iterations")
    if not isinstance(it, int) or isinstance(it, bool) or not MIN_ITERATIONS <= it <= MAX_ITERATIONS:
        raise VaultError(f"kdf.iterations: {MIN_ITERATIONS}..{MAX_ITERATIONS}")
    _b64(kdf.get("salt"), SALT_BYTES, "kdf.salt")
    return {"kdf": KDF, "iterations": it, "salt": kdf["salt"]}


def _name(value: Any) -> str:
    name = " ".join(str(value or "").split())[:MAX_NAME]
    if not name or "/" in name or "\\" in name or "\0" in name:
        raise VaultError("name: a plain file name is required")
    return name


@dataclass
class VaultItem:
    id: str
    name: str
    """Plaintext name; "" when hidden."""
    hidden: bool
    name_nonce: str
    name_ct: str
    mime: str
    size: int
    """Plaintext size as the client reported it."""
    kdf: dict[str, Any]
    nonce: str
    created_at: str
    updated_at: str

    @property
    def label(self) -> str:
        return HIDDEN_NAME if self.hidden else self.name

    def line(self) -> str:
        """How Jarvis sees it: name only, never content."""
        day = self.created_at[:10]
        return f"{MARK} vault:{self.id[:8]} {self.label} (vault, {day}; only openable in the app)"

    def as_dict(self) -> dict[str, Any]:
        """For the app / browser page (no ciphertext; the blob has its own route)."""
        return {
            "id": self.id,
            "name": self.name,
            "hidden": self.hidden,
            "name_nonce": self.name_nonce,
            "name_ct": self.name_ct,
            "mime": self.mime,
            "size": self.size,
            "kdf": self.kdf,
            "nonce": self.nonce,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }


_COLS = (
    "id, name, hidden, name_nonce, name_ct, mime, size, kdf, iterations, salt, nonce, created_at, updated_at"
)


class VaultStore:
    def __init__(self, root: Path, clock: Callable[[], float] = time.time, max_bytes: int = 25 << 20) -> None:
        self.root = root
        self.blobs = root / "blobs"
        self.blobs.mkdir(parents=True, exist_ok=True)
        for p in (root, self.blobs):
            p.chmod(0o700)
        self.clock = clock
        self.max_bytes = max_bytes
        self._db = locked_connect(root / "vault.db")
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute(
            """CREATE TABLE IF NOT EXISTS vault_config (
                k INTEGER PRIMARY KEY CHECK (k = 1),
                format INTEGER NOT NULL, kdf TEXT NOT NULL, iterations INTEGER NOT NULL, salt TEXT NOT NULL,
                check_nonce TEXT NOT NULL, check_ct TEXT NOT NULL, updated_at TEXT NOT NULL
            )"""
        )
        self._db.execute(
            """CREATE TABLE IF NOT EXISTS vault_items (
                id TEXT PRIMARY KEY, name TEXT NOT NULL, hidden INTEGER NOT NULL DEFAULT 0,
                name_nonce TEXT NOT NULL DEFAULT '', name_ct TEXT NOT NULL DEFAULT '',
                mime TEXT NOT NULL, size INTEGER NOT NULL, kdf TEXT NOT NULL, iterations INTEGER NOT NULL,
                salt TEXT NOT NULL, nonce TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
            )"""
        )
        self._db.commit()

    def _now(self) -> str:
        return datetime.fromtimestamp(self.clock(), UTC).isoformat(timespec="seconds")

    # ---- config (KDF salt + a check value to verify the passphrase on the client) ----------------

    def config(self) -> dict[str, Any] | None:
        r = self._db.execute(
            "SELECT format, kdf, iterations, salt, check_nonce, check_ct, updated_at FROM vault_config"
        ).fetchone()
        if r is None:
            return None
        return {
            "format": r[0],
            "kdf": {"kdf": r[1], "iterations": r[2], "salt": r[3]},
            "check_nonce": r[4],
            "check_ct": r[5],
            "updated_at": r[6],
        }

    def set_config(self, data: dict[str, Any]) -> dict[str, Any]:
        kdf = check_kdf(data.get("kdf"))
        _b64(data.get("check_nonce"), NONCE_BYTES, "check_nonce")
        if len(_b64(data.get("check_ct"), None, "check_ct")) <= TAG_BYTES:
            raise VaultError("check_ct: too short")
        self._db.execute(
            """INSERT OR REPLACE INTO vault_config
               (k, format, kdf, iterations, salt, check_nonce, check_ct, updated_at)
               VALUES (1, ?, ?, ?, ?, ?, ?, ?)""",
            (
                FORMAT,
                kdf["kdf"],
                kdf["iterations"],
                kdf["salt"],
                data["check_nonce"],
                data["check_ct"],
                self._now(),
            ),  # fmt: skip
        )
        self._db.commit()
        log.info("vault: passphrase config set")
        out = self.config()
        assert out is not None
        return out

    # ---- items -------------------------------------------------------------------------------

    def _row(self, r: tuple) -> VaultItem:
        return VaultItem(
            r[0], r[1], bool(r[2]), r[3], r[4], r[5], r[6], {"kdf": r[7], "iterations": r[8], "salt": r[9]},
            r[10], r[11], r[12],
        )  # fmt: skip

    def get(self, item_id: str) -> VaultItem | None:
        if not _ID.match(str(item_id)):
            return None
        r = self._db.execute(f"SELECT {_COLS} FROM vault_items WHERE id = ?", (item_id,)).fetchone()
        return self._row(r) if r else None

    def list(self) -> list[VaultItem]:
        return [
            self._row(r)
            for r in self._db.execute(f"SELECT {_COLS} FROM vault_items ORDER BY created_at DESC, id")
        ]

    def find(self, query: str, limit: int = 20) -> list[VaultItem]:
        """Items whose (plaintext) name contains every word; hidden items never match."""
        words = [w.lower() for w in query.split() if w.strip()][:8]
        hits = [i for i in self.list() if not i.hidden and all(w in i.name.lower() for w in words)]
        return hits[: max(1, limit)]

    def by_name(self, name: str) -> VaultItem | None:
        n = str(name or "").strip().lower()
        return next((i for i in self.list() if not i.hidden and n and i.name.lower() == n), None)

    def blob_path(self, item: VaultItem) -> Path:
        return self.blobs / f"{item.id}{BLOB_SUFFIX}"

    def blob(self, item_id: str) -> bytes | None:
        """Ciphertext as stored (for the owner's client only; never handed to the model)."""
        item = self.get(item_id)
        if item is None:
            return None
        try:
            return self.blob_path(item).read_bytes()
        except OSError:
            return None

    def _name_fields(self, data: dict[str, Any]) -> tuple[str, bool, str, str]:
        hidden = bool(data.get("hidden"))
        if not hidden:
            return _name(data.get("name")), False, "", ""
        _b64(data.get("name_nonce"), NONCE_BYTES, "name_nonce")
        if len(_b64(data.get("name_ct"), None, "name_ct")) <= TAG_BYTES:
            raise VaultError("name_ct: too short")
        return "", True, data["name_nonce"], data["name_ct"]

    def put(self, item_id: str, data: dict[str, Any]) -> tuple[VaultItem, bool]:
        """Create or replace an item (ciphertext in `data["data"]`, base64). Returns (item, created)."""
        check_id(item_id)
        name, hidden, name_nonce, name_ct = self._name_fields(data)
        kdf = check_kdf(data.get("kdf"))
        _b64(data.get("nonce"), NONCE_BYTES, "nonce")
        blob = _b64(data.get("data"), None, "data")
        if len(blob) < TAG_BYTES:
            raise VaultError("data: not AES-GCM ciphertext")
        if len(blob) > self.max_bytes:
            raise VaultError(f"data: too large (max {self.max_bytes >> 20} MB)")
        mime = str(data.get("mime") or "application/octet-stream").lower()
        if not _MIME.match(mime):
            mime = "application/octet-stream"
        size = data.get("size")
        if not isinstance(size, int) or isinstance(size, bool) or size < 0:
            size = len(blob) - TAG_BYTES
        old = self.get(item_id)
        now = self._now()
        tmp = self.blobs / f".{item_id}.tmp"
        tmp.write_bytes(blob)
        tmp.chmod(0o600)
        tmp.replace(self.blobs / f"{item_id}{BLOB_SUFFIX}")
        try:
            self._db.execute(
                f"INSERT OR REPLACE INTO vault_items ({_COLS}) VALUES ({', '.join('?' * 13)})",
                (
                    item_id, name, int(hidden), name_nonce, name_ct, mime, size, kdf["kdf"],
                    kdf["iterations"], kdf["salt"], data["nonce"], old.created_at if old else now, now,
                ),
            )  # fmt: skip
            self._db.commit()
        except sqlite3.Error:
            if old is None:
                (self.blobs / f"{item_id}{BLOB_SUFFIX}").unlink(missing_ok=True)
            raise
        how = "replaced" if old else "added"
        log.info("vault: item %s %s (%d bytes ciphertext)", item_id[:8], how, len(blob))
        item = self.get(item_id)
        assert item is not None
        return item, old is None

    def rename(self, item_id: str, data: dict[str, Any]) -> VaultItem:
        item = self.get(item_id)
        if item is None:
            raise VaultError("no such item")
        name, hidden, name_nonce, name_ct = self._name_fields(data)
        self._db.execute(
            "UPDATE vault_items SET name = ?, hidden = ?, name_nonce = ?, name_ct = ?, updated_at = ?"
            " WHERE id = ?",
            (name, int(hidden), name_nonce, name_ct, self._now(), item_id),
        )
        self._db.commit()
        log.info("vault: item %s renamed", item_id[:8])
        out = self.get(item_id)
        assert out is not None
        return out

    def delete(self, item_id: str) -> bool:
        item = self.get(item_id)
        if item is None:
            return False
        self.blob_path(item).unlink(missing_ok=True)
        self._db.execute("DELETE FROM vault_items WHERE id = ?", (item_id,))
        self._db.commit()
        log.info("vault: item %s deleted", item_id[:8])
        return True
