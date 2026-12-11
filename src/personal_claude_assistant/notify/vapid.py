"""VAPID key pair, generated once and kept in data/vapid.json (chmod 600)."""

from __future__ import annotations

import base64
import json
import os
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from py_vapid import Vapid02


def _public_b64(vapid: Vapid02) -> str:
    raw = vapid.public_key.public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
    )
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def load_or_create(path: Path) -> tuple[Vapid02, str]:
    """Returns (vapid signer, url-safe base64 public key for `applicationServerKey`)."""
    try:
        pem = json.loads(path.read_text(encoding="utf-8"))["private_pem"]
        vapid = Vapid02.from_pem(pem.encode())
        return vapid, _public_b64(vapid)
    except (OSError, ValueError, KeyError):
        pass
    vapid = Vapid02()
    vapid.generate_keys()
    pem = vapid.private_pem().decode()
    public = _public_b64(vapid)
    path.parent.mkdir(parents=True, exist_ok=True)
    # created owner-only (not written first and narrowed afterwards)
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
        json.dump({"private_pem": pem, "public_key": public}, f)
    path.chmod(0o600)  # an existing, wider file
    return vapid, public
