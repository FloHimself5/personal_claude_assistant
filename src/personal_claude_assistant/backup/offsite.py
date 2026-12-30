"""Off-machine encrypted copy of the newest local backup.

The dated backup folder becomes one tar.gz (with a sha256 manifest), encrypted with the `age` binary to a
recipient, and is copied to an external-disk path and/or handed to a configured command (rclone style).
The key never lives in the repo: the recipient and the restore identity come from config or the OS
secret store (macOS Keychain, elsewhere `keyring`) and are never logged.
Everything external goes through `run`, so tests inject a fake."""

from __future__ import annotations

import json
import shutil
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
from collections.abc import Callable, Collection
from datetime import date
from pathlib import Path
from typing import Any

from ..config import OffsiteConfig
from ..util import secrets
from ..util.db import snapshot_uri
from .files import databases, documents, sha256

MANIFEST = "MANIFEST.json"
SUFFIX = ".tar.gz.age"
AGE_HEADERS = (b"age-encryption.org/", b"-----BEGIN AGE ENCRYPTED FILE-----")
SPARE = 1024**3
"""Free space packing and checking never use."""
Runner = Callable[[list[str]], "subprocess.CompletedProcess[str]"]


class OffsiteError(Exception):
    pass


def default_run(argv: list[str]) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(
            argv,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=3600,
            check=False,
        )
    except FileNotFoundError as e:
        raise OffsiteError(f"`{argv[0]}` not found on PATH (install it, e.g. `brew install age`)") from e
    except subprocess.TimeoutExpired as e:
        raise OffsiteError(f"`{argv[0]}` timed out") from e


def keyring_get(service: str, account: str) -> str:
    """The OS secret store through ``keyring`` (extra ``secrets``): Secret Service/KWallet on Linux,
    Credential Manager on Windows."""
    try:
        import keyring
    except ImportError:
        raise OffsiteError(
            "offsite: *_keychain needs the keyring package on this OS (`uv sync --extra secrets`)"
        ) from None
    try:
        value = keyring.get_password(service, account)
    except Exception as e:  # noqa: BLE001 - backend errors (no secret service, locked store, …)
        raise OffsiteError(f"offsite: keyring lookup failed ({type(e).__name__})") from None
    if not value or not value.strip():
        raise OffsiteError(f"Keyring item {service}/{account} not readable")
    return value.strip()


def keychain_get(
    service: str,
    account: str,
    *,
    platform: str = sys.platform,
    run: Callable[..., Any] = subprocess.run,
    keyring: Callable[[str, str], str] = keyring_get,
) -> str:
    """A secret from the macOS Keychain (``security``); on other systems from ``keyring``."""
    if secrets.resolve_backend(platform=platform) == "file":
        try:
            return secrets.get(service, account, backend="file").strip()
        except secrets.SecretError:
            return keyring(service, account)  # not in the file: OS keyring (extra), if any
    try:
        value = secrets.get(service, account, backend="keychain", run=run)
    except secrets.SecretError as e:
        if "lookup failed" in str(e):
            raise OffsiteError(f"offsite: Keychain lookup failed ({str(e).split('(')[-1]}") from None
        raise OffsiteError(f"Keychain item {service}/{account} not readable") from None
    return value.strip()


def expired(names: list[str], keep_daily: int, keep_weekly: int) -> list[str]:
    """Names (backup-YYYY-MM-DD.tar.gz.age) beyond the newest `keep_daily` days and the newest per week
    of the last `keep_weekly` weeks."""
    days: dict[date, str] = {}
    for n in names:
        try:
            days[date.fromisoformat(n.removeprefix("backup-").removesuffix(SUFFIX))] = n
        except ValueError:
            continue
    order = sorted(days, reverse=True)
    keep = set(order[:keep_daily])
    weeks: dict[tuple[int, int], date] = {}
    for d in order:
        weeks.setdefault(d.isocalendar()[:2], d)
    keep |= set(sorted(weeks.values(), reverse=True)[:keep_weekly])
    return [days[d] for d in order if d not in keep]


def is_encrypted(p: Path) -> bool:
    """Does the file start like the output of `age`?"""
    with p.open("rb") as f:
        return f.read(64).startswith(AGE_HEADERS)


def pack(folder: Path, out: Path, skip: Collection[str] = ()) -> int:
    """tar.gz of `folder` without `skip`, plus MANIFEST.json (path -> sha256). Returns the file count.
    Manifest paths use forward slashes on every OS, so a copy made on Windows verifies on Linux or macOS."""
    found = {p.relative_to(folder).as_posix(): p for p in sorted(folder.rglob("*")) if p.is_file()}
    files = {rel: sha256(p) for rel, p in found.items() if rel not in skip}
    gone = {f"backup/{rel}" for rel in skip}
    manifest = Path(str(out) + ".manifest")
    manifest.write_text(json.dumps({"day": folder.name, "files": files}), encoding="utf-8")
    try:
        with tarfile.open(out, "w:gz") as tf:
            tf.add(manifest, arcname=MANIFEST)
            tf.add(folder, arcname="backup", filter=lambda m: None if m.name in gone else m)
    finally:
        manifest.unlink(missing_ok=True)
    return len(files)


class Offsite:
    def __init__(
        self,
        cfg: OffsiteConfig,
        run: Runner = default_run,
        keychain: Any = keychain_get,
        usage: Callable[[Path], Any] = shutil.disk_usage,
    ) -> None:
        self.cfg, self.run, self.keychain, self.usage = cfg, run, keychain, usage
        self.work_dir: Path | None = None
        """Where archives are packed and checked: the private backup folder, because the system's temp folder
        is often in memory and too small for documents. None or missing: the system's."""
        self.missing = ""
        """What the last push had to leave out, in words."""

    def _temp(self) -> tempfile.TemporaryDirectory[str]:
        """Private (0700); one that a crash leaves behind is removed by the next backup (`*.partial`)."""
        at = self.work_dir if self.work_dir is not None and self.work_dir.is_dir() else None
        return tempfile.TemporaryDirectory(prefix="offsite-", suffix=".partial", dir=at)

    def _left_out(self, folder: Path, tmp: Path) -> set[str]:
        """Documents that stay out of the archive: all when they are not wanted, or when the archive would not
        fit with them (the databases must still get out). Sets `missing` in the second case."""
        self.missing = ""
        docs = documents(folder)
        if not docs or not self.cfg.documents:
            return set(docs)
        total = sum(p.stat().st_size for p in folder.rglob("*") if p.is_file())
        d = self._disk()
        why = ""
        if self.usage(tmp).free < 2 * total + SPARE:  # the archive and its encrypted twin
            why = "not enough free space to pack them"
        elif d is not None and self.usage(d).free < total:
            why = "not enough space on the external disk"
        if not why:
            return set()
        self.missing = f"{len(docs)} document(s) left out, {why}"
        return set(docs)

    def configured(self) -> bool:
        return bool(self.cfg.recipient or self.cfg.recipient_keychain) and bool(
            self.cfg.disk_path or self.cfg.command
        )

    # ---- keys (never printed) ----
    def _recipient(self) -> str:
        if self.cfg.recipient:
            return self.cfg.recipient
        if self.cfg.recipient_keychain:
            k = self.cfg.recipient_keychain
            return self.keychain(k.service, k.account)
        raise OffsiteError("offsite: no recipient configured")

    def _identity_file(self, tmp: Path) -> Path:
        if self.cfg.identity_file:
            p = Path(self.cfg.identity_file).expanduser()
            if not p.is_file():
                raise OffsiteError("offsite: identity_file not found")
            return p
        if self.cfg.identity_keychain:
            k = self.cfg.identity_keychain
            p = tmp / "identity"
            p.touch(mode=0o600)
            p.write_text(self.keychain(k.service, k.account) + "\n", encoding="utf-8")
            return p
        raise OffsiteError("offsite: no identity (identity_file / identity_keychain) for restore")

    @staticmethod
    def _fmt(argv: list[str], **kw: str) -> list[str]:
        return [a.format(**kw) for a in argv]

    # ---- destinations ----
    def _disk(self) -> Path | None:
        if not self.cfg.disk_path:
            return None
        p = Path(self.cfg.disk_path).expanduser()
        return p if p.is_dir() else None  # not mounted -> skipped

    def _remote_names(self) -> list[str]:
        names: list[str] = []
        if (d := self._disk()) is not None:
            names += [p.name for p in d.glob("backup-*" + SUFFIX)]
        if self.cfg.list_command:
            r = self.run(self.cfg.list_command)
            if r.returncode != 0:
                raise OffsiteError("offsite: list_command failed")
            names += [ln.strip() for ln in r.stdout.splitlines() if ln.strip().endswith(SUFFIX)]
        return sorted(set(names))

    # ---- push ----
    def push(self, folder: Path) -> list[str]:
        """Encrypt `folder` and copy it to every destination. Returns human notes (incl. skipped ones)."""
        if not self.configured():
            raise OffsiteError("offsite: set recipient and a destination")
        name = f"backup-{folder.name}{SUFFIX}"
        notes: list[str] = []
        with self._temp() as t:
            tmp = Path(t)
            plain, enc = tmp / "b.tar.gz", tmp / name
            pack(folder, plain, self._left_out(folder, tmp))
            if self.missing:
                notes.append(self.missing)
            r = self.run(["age", "-r", self._recipient(), "-o", str(enc), str(plain)])
            plain.unlink(missing_ok=True)
            if r.returncode != 0 or not enc.is_file():
                raise OffsiteError("age encryption failed")
            if not is_encrypted(enc):  # whatever `age` on this PATH is: nothing readable leaves the machine
                raise OffsiteError("the archive is not encrypted, nothing was sent")
            sent = 0
            if self.cfg.disk_path:
                d = self._disk()
                if d is None:
                    notes.append("external disk not mounted: skipped")
                else:
                    part = d / (name + ".part")
                    try:
                        shutil.copyfile(enc, part)
                        part.replace(d / name)
                    finally:
                        part.unlink(missing_ok=True)
                    sent += 1
                    notes.append("external disk ok")
            if self.cfg.command:
                r = self.run(self._fmt(self.cfg.command, file=str(enc), name=name))
                if r.returncode != 0:
                    raise OffsiteError("upload command failed")
                sent += 1
                notes.append("remote ok")
            if sent == 0:
                raise OffsiteError("no destination reachable: " + "; ".join(notes))
        notes += self.prune()
        return notes

    def prune(self) -> list[str]:
        names = self._remote_names()
        gone = expired(names, self.cfg.keep_daily, self.cfg.keep_weekly)
        d = self._disk()
        for n in gone:
            if d is not None:
                (d / n).unlink(missing_ok=True)
            if self.cfg.prune_command:
                self.run(self._fmt(self.cfg.prune_command, name=n))
        return [f"pruned {len(gone)}"] if gone else []

    # ---- restore verify ----
    def verify(self) -> dict[str, Any]:
        """Fetch + decrypt the newest remote copy into a temp dir; check the manifest and open the dbs."""
        try:
            return self._verify()
        except (OffsiteError, OSError, tarfile.TarError, ValueError, KeyError) as e:
            return {"ok": False, "detail": str(e)[:160] if isinstance(e, OffsiteError) else type(e).__name__}

    def _verify(self) -> dict[str, Any]:
        names = self._remote_names()
        if not names:
            raise OffsiteError("no off-machine copy found (disk not mounted?)")
        name = names[-1]
        # the key gets its own folder in the system's temp: never next to the backups
        with self._temp() as t, tempfile.TemporaryDirectory(prefix="offsite-key-") as k:
            tmp = Path(t)
            enc = tmp / name
            d = self._disk()
            if d is not None and (d / name).is_file():
                shutil.copyfile(d / name, enc)
            elif self.cfg.fetch_command:
                r = self.run(self._fmt(self.cfg.fetch_command, name=name, out=str(enc)))
                if r.returncode != 0 or not enc.is_file():
                    raise OffsiteError("fetch_command failed")
            else:
                raise OffsiteError("copy not reachable")
            plain = tmp / "b.tar.gz"
            r = self.run(["age", "-d", "-i", str(self._identity_file(Path(k))), "-o", str(plain), str(enc)])
            if r.returncode != 0 or not plain.is_file():
                raise OffsiteError("decryption failed (wrong identity?)")
            enc.unlink()
            if self.usage(tmp).free < plain.stat().st_size + SPARE:
                raise OffsiteError("not enough free disk space to unpack the copy")
            out = tmp / "x"
            out.mkdir()
            with tarfile.open(plain) as tf:
                tf.extractall(out, filter="data")
            manifest = json.loads((out / MANIFEST).read_text(encoding="utf-8"))["files"]
            bad = [
                rel
                for rel, sha in manifest.items()
                if not (out / "backup" / rel).is_file() or sha256(out / "backup" / rel) != sha
            ]
            if bad:
                raise OffsiteError(f"checksum mismatch: {len(bad)} file(s)")
            dbs = databases(out / "backup")
            for p in dbs:
                con = sqlite3.connect(snapshot_uri(p), uri=True)
                try:
                    res = con.execute("PRAGMA integrity_check").fetchone()
                finally:
                    con.close()
                if not res or res[0] != "ok":
                    raise OffsiteError(f"{p.name}: integrity check failed")
        return {"ok": True, "detail": f"{name}: {len(manifest)} files, {len(dbs)} db(s) ok"}
