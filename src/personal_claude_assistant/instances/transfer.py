"""Move an instance between machines: ``jarvis-instances migrate pack|unpack|rollback`` (docs/migration.md).

``pack`` writes ONE archive (tar.gz) with a manifest (sha256 per file, row counts, absolute paths).
SQLite files are copied with ``VACUUM INTO`` so a running instance is safe. Secrets (``.env``,
``data/secrets.json``) go only into an archive encrypted with ``age`` and only with an explicit flag;
values are never printed. ``unpack`` is a dry run unless ``apply``; it verifies everything in a staging
folder next to the target and swaps last, so a failure leaves the existing instance untouched. The
previous instance is kept as ``<name>.pre-migrate-<timestamp>`` for ``rollback``. Nothing here starts
an instance."""

from __future__ import annotations

import hashlib
import json
import platform as _platform
import re
import shutil
import sqlite3
import subprocess
import tarfile
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from .. import __version__
from ..util.osinfo import os_name
from .home import instance_dir, valid_name

MANIFEST = "MANIFEST.json"
PREFIX = "files/"
SECRET_FILES = (".env", "data/secrets.json")
SKIP_NAMES = {"bot.lock"}
SKIP_SUFFIXES = (".pyc", "-wal", "-shm", "-journal", ".lock")
SQLITE_MAGIC = b"SQLite format 3\x00"
SUFFIX = ".tar.gz"
AGE_SUFFIX = ".tar.gz.age"

Run = Callable[..., subprocess.CompletedProcess]


class TransferError(Exception):
    pass


def _vacuum_into(src: Path, dst: Path, *, read_only: bool) -> None:
    uri = f"file:{src}?mode=ro" if read_only else f"file:{src}"
    con = sqlite3.connect(uri, uri=True, timeout=30)
    try:
        con.execute("VACUUM INTO ?", (str(dst),))
    finally:
        con.close()


def _vacuum_copy(src: Path, dst: Path) -> None:
    """Consistent copy of a SQLite file. A lone WAL-mode file (an old ``.bak`` copy without -wal/-shm) can
    refuse a read-only open ("unable to open database file"); then copy it to a scratch folder and vacuum
    from the copy instead. The source is never written."""
    try:
        _vacuum_into(src, dst, read_only=True)
    except sqlite3.OperationalError:
        dst.unlink(missing_ok=True)
        with tempfile.TemporaryDirectory(prefix="pack-db-") as scratch:
            tmp = Path(scratch) / src.name
            shutil.copyfile(src, tmp)
            _vacuum_into(tmp, dst, read_only=False)


def _sha(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _is_sqlite(p: Path) -> bool:
    try:
        with p.open("rb") as f:
            return f.read(16) == SQLITE_MAGIC
    except OSError:
        return False


def _skip(rel: str) -> bool:
    name = rel.rsplit("/", 1)[-1]
    return name in SKIP_NAMES or name.endswith(SKIP_SUFFIXES) or "__pycache__" in rel.split("/")


def row_counts(db: Path) -> dict[str, int]:
    """Rows per table of one SQLite file (read only)."""
    out: dict[str, int] = {}
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=10)
    try:
        names = [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")]
        for n in names:
            if n.startswith("sqlite_"):
                continue
            q = '"' + n.replace('"', '""') + '"'
            out[n] = int(con.execute(f"SELECT COUNT(*) FROM {q}").fetchone()[0])
    finally:
        con.close()
    return out


def _abs_path(s: str) -> bool:
    return s.startswith(("/", "~")) or bool(re.match(r"^[A-Za-z]:[\\/]", s))


def absolute_paths(node: Any, key: str = "") -> list[tuple[str, str]]:
    """``(key, value)`` for every absolute path string in parsed YAML."""
    out: list[tuple[str, str]] = []
    if isinstance(node, dict):
        for k, v in node.items():
            out += absolute_paths(v, str(k))
    elif isinstance(node, list):
        for v in node:
            out += absolute_paths(v, key)
    elif isinstance(node, str) and _abs_path(node) and "\n" not in node and " " not in node.strip():
        out.append((key, node))
    return out


def config_paths(home: Path) -> list[tuple[str, str, str]]:
    """``(file, key, value)`` absolute paths in the instance's YAML files."""
    out: list[tuple[str, str, str]] = []
    for f in ("config.yaml", "agents.yaml"):
        p = home / f
        if not p.is_file():
            continue
        try:
            data = yaml.safe_load(p.read_text(encoding="utf-8"))
        except (OSError, yaml.YAMLError):
            continue
        out += [(f, k, v) for k, v in absolute_paths(data)]
    return out


# --- pack -----------------------------------------------------------------------------------------------


def _collect(home: Path, include_secrets: bool) -> list[str]:
    rels: list[str] = []
    for p in sorted(home.rglob("*")):
        if not p.is_file() or p.is_symlink():
            continue
        rel = p.relative_to(home).as_posix()
        if _skip(rel):
            continue
        if rel in SECRET_FILES and not include_secrets:
            continue
        rels.append(rel)
    return rels


def _age(run: Run | None, which: Callable[[str], str | None]) -> Run:
    if which("age") is None:
        raise TransferError(
            "age is not installed (e.g. `brew install age`); secrets are not exported without it"
        )
    return run or subprocess.run


def pack(
    home: Path,
    out: Path,
    *,
    include_secrets: bool = False,
    age_recipient: str = "",
    run: Run | None = None,
    which: Callable[[str], str | None] = shutil.which,
    platform: str | None = None,
    registry: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Write the archive; returns the manifest. Refuses secrets without a working ``age`` setup."""
    home = home.resolve()
    if not (home / "config.yaml").is_file():
        raise TransferError(f"{home} is not an instance folder (no config.yaml)")
    if include_secrets:
        if not age_recipient:
            raise TransferError("--include-secrets needs --age-recipient (the archive is encrypted with age)")
        runner = _age(run, which)
    if include_secrets and not out.name.endswith(AGE_SUFFIX):
        raise TransferError(f"an archive with secrets must be named *{AGE_SUFFIX}")
    if not include_secrets and out.name.endswith(".age"):
        raise TransferError("encrypted output is only for --include-secrets")
    rels = _collect(home, include_secrets)
    files: dict[str, str] = {}
    counts: dict[str, dict[str, int]] = {}
    with tempfile.TemporaryDirectory(prefix="pack-") as t:
        stage = Path(t) / "stage"
        for rel in rels:
            src, dst = home / rel, stage / PREFIX / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            if _is_sqlite(src):
                _vacuum_copy(src, dst)
                counts[rel] = row_counts(dst)
            else:
                shutil.copyfile(src, dst)
            files[rel] = _sha(dst)
        manifest = {
            "format": 1,
            "version": __version__,
            "created": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "source_platform": os_name(platform),
            "source_machine": _platform.machine(),
            "instance": home.name,
            "source_home": str(home),
            "registry": registry or {},
            "encrypted": include_secrets,
            "files": files,
            "secret_files": [r for r in rels if r in SECRET_FILES],
            "row_counts": counts,
            "absolute_paths": [
                {"file": f, "key": k, "value": v} for f, k, v in config_paths(stage / "files")
            ],
        }
        plain = Path(t) / "archive.tar.gz"
        mf = Path(t) / MANIFEST
        mf.write_text(json.dumps(manifest, indent=1), encoding="utf-8")
        with tarfile.open(plain, "w:gz") as tf:
            tf.add(mf, arcname=MANIFEST)
            tf.add(stage / "files", arcname="files")
        out.parent.mkdir(parents=True, exist_ok=True)
        if include_secrets:
            r = runner(
                ["age", "-r", age_recipient, "-o", str(out), str(plain)], capture_output=True, text=True
            )
            if r.returncode != 0 or not out.is_file():
                out.unlink(missing_ok=True)
                raise TransferError("age encryption failed (check the recipient)")
        else:
            shutil.copyfile(plain, out)
    return manifest


# --- unpack ---------------------------------------------------------------------------------------------


def _extract(archive: Path, dest: Path, identity: Path | None, run: Run | None) -> dict[str, Any]:
    """Archive -> ``dest/files`` + manifest (validated members only)."""
    src = archive
    tmp: tempfile.TemporaryDirectory | None = None
    try:
        if archive.name.endswith(".age"):
            if identity is None:
                raise TransferError("encrypted archive: pass --age-identity <file>")
            if shutil.which("age") is None and run is None:
                raise TransferError("age is not installed (e.g. `brew install age`)")
            tmp = tempfile.TemporaryDirectory(prefix="unage-")
            src = Path(tmp.name) / "a.tar.gz"
            r = (run or subprocess.run)(
                ["age", "-d", "-i", str(identity), "-o", str(src), str(archive)],
                capture_output=True,
                text=True,
            )
            if r.returncode != 0 or not src.is_file():
                raise TransferError("age decryption failed (wrong identity?)")
        try:
            tf = tarfile.open(src, "r:gz")
        except (tarfile.TarError, OSError) as e:
            raise TransferError(f"not a readable archive ({type(e).__name__})") from None
        with tf:
            manifest: dict[str, Any] | None = None
            for m in tf:
                parts = Path(m.name).parts
                if m.name.startswith("/") or ".." in parts:
                    raise TransferError(f"unsafe path in archive: {m.name!r}")
                if m.name == MANIFEST and m.isfile():
                    f = tf.extractfile(m)
                    manifest = json.loads(f.read().decode("utf-8")) if f else None
                elif m.isdir():
                    continue
                elif m.isfile() and m.name.startswith(PREFIX):
                    target = dest / m.name
                    target.parent.mkdir(parents=True, exist_ok=True)
                    f = tf.extractfile(m)
                    if f is None:
                        raise TransferError(f"unreadable member {m.name!r}")
                    with target.open("wb") as o:
                        shutil.copyfileobj(f, o)
                else:
                    raise TransferError(f"unexpected entry in archive: {m.name!r}")
        if manifest is None:
            raise TransferError("archive has no manifest")
        return manifest
    finally:
        if tmp:
            tmp.cleanup()


def verify_files(manifest: dict[str, Any], files_dir: Path) -> list[str]:
    """Problems: tampered, missing or unlisted files."""
    problems: list[str] = []
    listed = manifest.get("files", {})
    for rel, sha in listed.items():
        p = files_dir / rel
        if not p.is_file():
            problems.append(f"missing: {rel}")
        elif _sha(p) != sha:
            problems.append(f"checksum mismatch: {rel}")
    on_disk = {p.relative_to(files_dir).as_posix() for p in files_dir.rglob("*") if p.is_file()}
    problems += [f"not in manifest: {r}" for r in sorted(on_disk - set(listed))]
    return problems


def verify_dbs(manifest: dict[str, Any], files_dir: Path) -> list[str]:
    """Problems from ``PRAGMA integrity_check`` and row counts vs the manifest."""
    problems: list[str] = []
    for rel, expected in manifest.get("row_counts", {}).items():
        db = files_dir / rel
        try:
            con = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=10)
            try:
                res = con.execute("PRAGMA integrity_check").fetchone()[0]
            finally:
                con.close()
            if res != "ok":
                problems.append(f"integrity_check failed: {rel}")
            if row_counts(db) != expected:
                problems.append(f"row counts differ from the manifest: {rel}")
        except sqlite3.Error as e:
            problems.append(f"{rel}: {type(e).__name__}")
    return problems


def rewrite_config_paths(files_dir: Path, old_home: str, new_home: str) -> tuple[list[str], list[str]]:
    """Replace the source home prefix in the YAML files. Returns ``(rewritten, warnings)``; other absolute
    paths (offsite disk_path, ...) are only flagged."""
    rewritten: list[str] = []
    warnings: list[str] = []
    for f, k, v in config_paths(files_dir):
        base = old_home.rstrip("/\\")
        if old_home and (v == old_home or v.startswith((base + "/", base + "\\"))):
            rewritten.append(f"{f}: {k}")
        else:
            warnings.append(f"{f}: {k} = {v} (absolute path outside the old instance folder; fix by hand)")
    if old_home and old_home != new_home:
        for f in ("config.yaml", "agents.yaml"):
            p = files_dir / f
            if p.is_file():
                text = p.read_text(encoding="utf-8")
                if old_home in text:
                    p.write_text(text.replace(old_home, new_home), encoding="utf-8")
    return rewritten, warnings


def _features_unavailable(files_dir: Path, platform: str | None) -> list[str]:
    """Enabled features that cannot work on this machine (doctor's platform report); best effort."""
    try:
        from ..config import load_settings
        from ..doctor.platform import platform_report

        settings = load_settings(files_dir / "config.yaml")
        where, inactive, problems = platform_report(settings, **({"platform": platform} if platform else {}))
        return [f"inactive here: {i}" for i in inactive] + [f"needs setup: {p}" for p in problems]
    except Exception as e:  # noqa: BLE001 - a config that does not load is a finding, not a crash
        return [f"could not check features ({type(e).__name__})"]


@dataclass
class UnpackReport:
    name: str
    target: Path
    manifest: dict[str, Any] = field(default_factory=dict)
    lines: list[str] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    applied: bool = False
    saved: Path | None = None

    @property
    def ok(self) -> bool:
        return not self.problems


def _stamp() -> str:
    return time.strftime("%Y%m%d-%H%M%S")


def unpack(
    archive: Path,
    name: str,
    root: Path,
    *,
    apply: bool = False,
    identity: Path | None = None,
    run: Run | None = None,
    platform: str | None = None,
    doctor: Callable[[Path], list[str]] | None = None,
) -> UnpackReport:
    if not valid_name(name):
        raise TransferError(f"invalid instance name {name!r} (lowercase letters, digits, - and _)")
    target = instance_dir(name, root)
    rep = UnpackReport(name, target)
    parent = target.parent
    parent.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix=f".{name}.migrate-", dir=parent))
    try:
        man = rep.manifest = _extract(archive, stage, identity, run)
        files_dir = stage / "files"
        files_dir.mkdir(exist_ok=True)
        rep.problems += verify_files(man, files_dir)
        if rep.problems:
            return rep
        size = sum(p.stat().st_size for p in files_dir.rglob("*") if p.is_file())
        free = shutil.disk_usage(parent).free
        rep.lines.append(
            f"archive: instance '{man.get('instance')}' from {man.get('source_platform')}, "
            f"version {man.get('version')}, {len(man.get('files', {}))} files, {size // 1024} KiB"
        )
        rep.lines.append(
            f"target: {target}" + (" (exists: kept as .pre-migrate-<time>)" if target.exists() else "")
        )
        if free < size * 2:
            rep.problems.append(
                f"not enough free space: need ~{size * 2 // 1024} KiB, have {free // 1024} KiB"
            )
        sec = man.get("secret_files", [])
        rep.lines.append(
            "secrets in archive: " + (", ".join(sec) if sec else "none (set them up on this machine)")
        )
        rewritten, warns = rewrite_config_paths(files_dir, str(man.get("source_home", "")), str(target))
        rep.lines += [f"rewrite path: {r}" for r in rewritten]
        rep.lines += [f"WARNING: {w}" for w in warns]
        rep.lines += [f"features: {f}" for f in _features_unavailable(files_dir, platform)]
        rep.problems += verify_dbs(man, files_dir)
        if rep.problems or not apply:
            return rep
        # swap: the old instance is moved aside, never deleted
        final = stage.parent / f".{name}.new-{_stamp()}"
        files_dir.rename(final)
        if target.exists():
            rep.saved = parent / f"{name}.pre-migrate-{_stamp()}"
            target.rename(rep.saved)
        final.rename(target)
        for rel in man.get("secret_files", []):
            (target / rel).chmod(0o600)
        rep.applied = True
        rep.lines.append(f"restored to {target}" + (f"; previous kept at {rep.saved}" if rep.saved else ""))
        rep.lines.append(_register(man, name, root, target))
        if doctor:
            rep.lines += [f"doctor: {x}" for x in doctor(target)]
        rep.lines.append("not started: check the notes in docs/migration.md, then start it yourself")
        return rep
    finally:
        shutil.rmtree(stage, ignore_errors=True)


def _config_port(home: Path) -> int:
    """``dashboard.port`` of a restored config, 0 when absent."""
    try:
        cfg = yaml.safe_load((home / "config.yaml").read_text(encoding="utf-8")) or {}
        return int((cfg.get("dashboard") or {}).get("port") or 0)
    except (OSError, ValueError, TypeError, yaml.YAMLError):
        return 0


def _register(man: dict[str, Any], name: str, root: Path, target: Path) -> str:
    """Put the restored instance into this machine's registry (``instances.yaml``) so ``jarvis-instances``
    knows it. An existing entry is kept; a port already used by another instance gets the next free one and
    the restored config is patched to match. Does not install or start a service."""
    from .cli import patch_config
    from .registry import Instance, find, load, next_free_port, upsert

    if find(name, root) is not None:
        return f"registry: '{name}' is already registered here (kept)"
    reg = man.get("registry") or {}
    items = load(root)
    port = _config_port(target) or int(reg.get("port") or 0)
    note = ""
    if not port or any(i.port == port for i in items):
        old = port
        port = next_free_port(items)
        cfg = target / "config.yaml"
        cfg.write_text(patch_config(cfg.read_text(encoding="utf-8"), port), encoding="utf-8")
        note = (
            f" (port {old} was taken or unknown; config.yaml now uses {port})" if old else f" (port {port})"
        )
    upsert(
        Instance(
            name=name,
            port=port,
            color=str(reg.get("color") or ""),
            enabled=bool(reg.get("enabled", True)),
            person=str(reg.get("person") or ""),
            role=str(reg.get("role") or ""),
        ),
        root,
    )
    return (
        f"registry: '{name}' registered on port {port}{note}; "
        f"install the service with `jarvis-instances start {name}`"
    )


def default_doctor(home: Path) -> list[str]:
    """Doctor's platform check against the restored config (the other checks need a running instance)."""
    import asyncio

    from ..config import load_settings
    from ..doctor.platform import check_platform

    try:
        c = asyncio.run(check_platform(load_settings(home / "config.yaml")))
        return [f"{c.name}: {'ok' if c.ok else 'FAIL'} - {c.detail}"]
    except Exception as e:  # noqa: BLE001
        return [f"could not run: {type(e).__name__}"]


# --- rollback -------------------------------------------------------------------------------------------


def rollback(name: str, root: Path) -> str:
    target = instance_dir(name, root)
    saved = sorted(target.parent.glob(f"{name}.pre-migrate-*"))
    if not saved:
        raise TransferError(f"no {name}.pre-migrate-* folder to go back to")
    prev = saved[-1]
    note = ""
    if target.exists():
        aside = target.parent / f"{name}.rolled-back-{_stamp()}"
        target.rename(aside)
        note = f"; the migrated copy is kept at {aside}"
    prev.rename(target)
    return f"restored {prev.name} as {target}{note}"


__all__ = ["TransferError", "pack", "unpack", "rollback", "default_doctor", "UnpackReport"]
