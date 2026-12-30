"""Paired devices and one-time pairing codes (SQLite; only hashes of codes and tokens are stored)."""

from __future__ import annotations

import hashlib
import re
import secrets
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from personal_claude_assistant.util.db import connect as locked_connect

CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # no 0/O, 1/I
CODE_LEN = 8
CODE_TTL = 600.0
MAX_NAME = 40
ROLE_OWNER = "owner"
ROLE_KIOSK = "kiosk"

SCHEMA = """
CREATE TABLE IF NOT EXISTS app_devices (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    user_id TEXT NOT NULL,
    token_hash TEXT NOT NULL UNIQUE,
    created REAL NOT NULL,
    last_seen REAL,
    revoked REAL,
    app_version TEXT,
    role TEXT NOT NULL DEFAULT 'owner'
);
CREATE TABLE IF NOT EXISTS app_pair_codes (
    code_hash TEXT PRIMARY KEY,
    user_id TEXT NOT NULL,
    expires REAL NOT NULL,
    used REAL,
    role TEXT NOT NULL DEFAULT 'owner'
);
CREATE TABLE IF NOT EXISTS app_download_codes (
    code_hash TEXT PRIMARY KEY,
    expires REAL NOT NULL
);
"""


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def normalize_code(code: str) -> str:
    return re.sub(r"[\s-]", "", code).upper()


def clean_name(name: str) -> str:
    name = re.sub(r"[\x00-\x1f\x7f]+", " ", name).strip()
    return name[:MAX_NAME] or "device"


@dataclass
class Device:
    id: int
    name: str
    user_id: str
    created: float
    last_seen: float | None
    revoked: float | None
    role: str = ROLE_OWNER

    @property
    def is_kiosk(self) -> bool:
        return self.role == ROLE_KIOSK


class DeviceStore:
    def __init__(self, path: Path, clock: Callable[[], float] = time.time) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self._db = locked_connect(path)
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.executescript(SCHEMA)
        cols = {r[1] for r in self._db.execute("PRAGMA table_info(app_devices)")}
        if "app_version" not in cols:  # db from before app versions were recorded
            self._db.execute("ALTER TABLE app_devices ADD COLUMN app_version TEXT")
        for table in ("app_devices", "app_pair_codes"):  # db from before device roles
            if "role" not in {r[1] for r in self._db.execute(f"PRAGMA table_info({table})")}:
                self._db.execute(f"ALTER TABLE {table} ADD COLUMN role TEXT NOT NULL DEFAULT 'owner'")
        self._db.commit()
        self.clock = clock

    # ---- pairing ----------------------------------------------------------------------------

    def new_code(self, user_id: str, ttl: float = CODE_TTL, role: str = ROLE_OWNER) -> tuple[str, float]:
        """A fresh one-time code for `user_id`; returns (code, expires_at). Expired codes are purged.
        The device that redeems it gets `role` (a kiosk is restricted by the server)."""
        now = self.clock()
        self._db.execute("DELETE FROM app_pair_codes WHERE expires < ? OR used IS NOT NULL", (now,))
        code = "".join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_LEN))
        self._db.execute(
            "INSERT INTO app_pair_codes (code_hash, user_id, expires, role) VALUES (?,?,?,?)",
            (_hash(code), user_id, now + ttl, role),
        )
        self._db.commit()
        return code, now + ttl

    def redeem(self, code: str, device_name: str) -> tuple[str, Device] | None:
        """Use `code` once: a new device with a random token (returned once, stored hashed)."""
        with self._db.lock:
            return self._redeem(code, device_name)

    def _redeem(self, code: str, device_name: str) -> tuple[str, Device] | None:
        now = self.clock()
        h = _hash(normalize_code(code))
        row = self._db.execute(
            "SELECT user_id, role FROM app_pair_codes WHERE code_hash = ? AND used IS NULL AND expires >= ?",
            (h, now),
        ).fetchone()
        if row is None:
            return None
        cur = self._db.execute(
            "UPDATE app_pair_codes SET used = ? WHERE code_hash = ? AND used IS NULL", (now, h)
        )
        if cur.rowcount != 1:  # raced with another redeem
            self._db.commit()
            return None
        token = secrets.token_urlsafe(32)
        name = self._unique_name(clean_name(device_name))
        cur = self._db.execute(
            "INSERT INTO app_devices (name, user_id, token_hash, created, role) VALUES (?,?,?,?,?)",
            (name, row[0], _hash(token), now, row[1]),
        )
        self._db.commit()
        return token, Device(int(cur.lastrowid or 0), name, row[0], now, None, None, row[1])

    def new_download_code(self, ttl: float = CODE_TTL) -> tuple[str, float]:
        """A one-time code that only fetches the app (``app_api/download.py``). Kept apart from the pairing
        codes, so it can never become a device token."""
        now = self.clock()
        code = "".join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_LEN))
        with self._db.lock:
            self._db.execute("DELETE FROM app_download_codes WHERE expires < ?", (now,))
            self._db.execute("INSERT INTO app_download_codes VALUES (?,?)", (_hash(code), now + ttl))
            self._db.commit()
        return code, now + ttl

    def redeem_download(self, code: str) -> bool:
        """Use a download code once."""
        with self._db.lock:
            cur = self._db.execute(
                "DELETE FROM app_download_codes WHERE code_hash = ? AND expires >= ?",
                (_hash(normalize_code(code)), self.clock()),
            )
            self._db.commit()
            return cur.rowcount == 1

    def pair_local_kiosk(self, user_id: str, name: str) -> tuple[str, Device]:
        """A kiosk token without a code (`kiosk.auto_pair_local`, checked by the caller). One device per name:
        the kiosk row of that name is reused with a new token (the old one stops working) so the table and the
        kiosk's chat do not grow on each re-pair."""
        with self._db.lock:
            now = self.clock()
            token, name = secrets.token_urlsafe(32), clean_name(name)
            rows = self._db.execute(
                "SELECT id FROM app_devices WHERE role = ? AND lower(name) = lower(?) ORDER BY id",
                (ROLE_KIOSK, name),
            ).fetchall()
            if rows:
                dev_id = int(rows[0][0])
                self._db.execute(
                    "UPDATE app_devices SET token_hash = ?, user_id = ?, created = ?, last_seen = NULL, "
                    "revoked = NULL WHERE id = ?",
                    (_hash(token), user_id, now, dev_id),
                )
                for (other,) in rows[1:]:
                    self._db.execute(
                        "UPDATE app_devices SET revoked = ? WHERE id = ? AND revoked IS NULL", (now, other)
                    )
            else:
                cur = self._db.execute(
                    "INSERT INTO app_devices (name, user_id, token_hash, created, role) VALUES (?,?,?,?,?)",
                    (name, user_id, _hash(token), now, ROLE_KIOSK),
                )
                dev_id = int(cur.lastrowid or 0)
            self._db.commit()
        return token, Device(dev_id, name, user_id, now, None, None, ROLE_KIOSK)

    def _unique_name(self, name: str) -> str:
        taken = {d.name for d in self.list() if d.revoked is None}
        n, candidate = 2, name
        while candidate in taken:
            candidate, n = f"{name} ({n})", n + 1
        return candidate

    # ---- auth -------------------------------------------------------------------------------

    def authenticate(self, token: str) -> Device | None:
        """The active device for `token` (constant-time hash comparison) and bump its last_seen."""
        if not token:
            return None
        h = _hash(token).encode()
        found: Device | None = None
        for d, th in self._active_with_hashes():
            if secrets.compare_digest(th.encode(), h):
                found = d
        if found is not None:
            now = self.clock()
            if found.last_seen is None or now - found.last_seen > 60:
                self._db.execute("UPDATE app_devices SET last_seen = ? WHERE id = ?", (now, found.id))
                self._db.commit()
            found.last_seen = now
        return found

    def _active_with_hashes(self) -> list[tuple[Device, str]]:
        rows = self._db.execute(
            "SELECT id, name, user_id, created, last_seen, revoked, role, token_hash FROM app_devices "
            "WHERE revoked IS NULL"
        ).fetchall()
        return [(Device(*r[:7]), r[7]) for r in rows]

    # ---- management -------------------------------------------------------------------------

    def list(self, include_revoked: bool = False) -> list[Device]:
        sql = "SELECT id, name, user_id, created, last_seen, revoked, role FROM app_devices"
        if not include_revoked:
            sql += " WHERE revoked IS NULL"
        return [Device(*r) for r in self._db.execute(sql + " ORDER BY id").fetchall()]

    def revoke(self, name: str) -> int:
        """Revoke active devices called `name` (case-insensitive); returns how many."""
        cur = self._db.execute(
            "UPDATE app_devices SET revoked = ? WHERE revoked IS NULL AND lower(name) = lower(?)",
            (self.clock(), name.strip()),
        )
        self._db.commit()
        return cur.rowcount

    def set_app_version(self, device_id: int, app_version: str) -> None:
        """Record the app version a device reported (only written when it changed)."""
        v = re.sub(r"[^\w.+-]", "", app_version)[:32]
        if v:
            self._db.execute(
                "UPDATE app_devices SET app_version = ? WHERE id = ? AND app_version IS NOT ?",
                (v, device_id, v),
            )
            self._db.commit()

    def app_versions(self) -> list[dict[str, float | str | None]]:
        """App version and last-seen time of each active device (no names: counts-only ops view)."""
        rows = self._db.execute(
            "SELECT app_version, last_seen FROM app_devices WHERE revoked IS NULL ORDER BY id"
        ).fetchall()
        return [{"app_version": v, "last_seen": seen} for v, seen in rows]

    def is_active(self, device_id: int) -> bool:
        row = self._db.execute(
            "SELECT 1 FROM app_devices WHERE id = ? AND revoked IS NULL", (device_id,)
        ).fetchone()
        return row is not None

    def close(self) -> None:
        self._db.close()
