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
import os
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


def yaml_files(home: Path) -> list[str]:
    """Instance YAML files that may hold absolute paths: config.yaml, agents.yaml and every ``data/*.yaml``
    (agents_dynamic.yaml, ...)."""
    names = ["config.yaml", "agents.yaml"]
    data = home / "data"
    if data.is_dir():
        names += [f"data/{p.name}" for p in sorted(data.iterdir()) if p.suffix in (".yaml", ".yml")]
    return [n for n in names if (home / n).is_file()]


def config_paths(home: Path) -> list[tuple[str, str, str]]:
    """``(file, key, value)`` absolute paths in the instance's YAML files."""
    out: list[tuple[str, str, str]] = []
    for f in yaml_files(home):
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


def _walk(base: Path, skip_top: tuple[str, ...] = ()) -> tuple[list[str], list[dict[str, str]]]:
    """``(files, links)`` below ``base`` (relative, sorted). Symlinks are never followed: a link is only
    recorded with its original target text."""
    rels: list[str] = []
    links: list[dict[str, str]] = []
    for dirpath, dirnames, filenames in os.walk(base, followlinks=False):
        here = Path(dirpath)
        if here == base:
            dirnames[:] = [d for d in dirnames if d not in skip_top]
        for n in dirnames + filenames:
            p = here / n
            rel = p.relative_to(base).as_posix()
            if _skip(rel):
                continue
            if p.is_symlink():
                links.append({"path": rel, "target": os.readlink(p)})
            elif p.is_file():
                rels.append(rel)
    rels.sort()
    links.sort(key=lambda x: x["path"])
    return rels, links


def _collect(home: Path, include_secrets: bool) -> list[str]:
    return [r for r in _walk(home)[0] if include_secrets or r not in SECRET_FILES]


def _stage_files(src_root: Path, rels: list[str], stage: Path) -> tuple[dict[str, str], dict[str, dict]]:
    """Copy files into ``stage/files`` (SQLite via VACUUM INTO); returns ``(sha256, row counts)``."""
    files: dict[str, str] = {}
    counts: dict[str, dict[str, int]] = {}
    for rel in rels:
        src, dst = src_root / rel, stage / PREFIX / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        if _is_sqlite(src):
            _vacuum_copy(src, dst)
            counts[rel] = row_counts(dst)
        else:
            shutil.copyfile(src, dst)
        files[rel] = _sha(dst)
    (stage / "files").mkdir(parents=True, exist_ok=True)
    return files, counts


def _write_archive(t: str, stage: Path, manifest: dict[str, Any]) -> Path:
    plain = Path(t) / "archive.tar.gz"
    mf = Path(t) / MANIFEST
    mf.write_text(json.dumps(manifest, indent=1), encoding="utf-8")
    with tarfile.open(plain, "w:gz") as tf:
        tf.add(mf, arcname=MANIFEST)
        tf.add(stage / "files", arcname="files")
    return plain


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
    _, links = _walk(home)
    with tempfile.TemporaryDirectory(prefix="pack-") as t:
        stage = Path(t) / "stage"
        files, counts = _stage_files(home, rels, stage)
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
            "links": links,
            "secret_files": [r for r in rels if r in SECRET_FILES],
            "row_counts": counts,
            "absolute_paths": [
                {"file": f, "key": k, "value": v} for f, k, v in config_paths(stage / "files")
            ],
        }
        plain = _write_archive(t, stage, manifest)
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


MAPPING_FILES = ("config.yaml", "agents.yaml", "data/agents_dynamic.yaml")


def parse_rewrite_home(items: list[str] | None) -> list[tuple[str, str]]:
    """``OLD=NEW`` strings -> ``(old, new)`` pairs (both absolute, no trailing slash)."""
    out: list[tuple[str, str]] = []
    for item in items or []:
        old, sep, new = item.partition("=")
        old, new = old.strip().rstrip("/\\"), new.strip().rstrip("/\\")
        if not sep or not old or not new or not (_abs_path(old) and _abs_path(new)):
            raise TransferError(f"--rewrite-home needs OLD=NEW with absolute paths, got {item!r}")
        out.append((old, new))
    return out


def _under(v: str, base: str) -> bool:
    base = base.rstrip("/\\")
    return bool(base) and (v == base or v.startswith((base + "/", base + "\\")))


def _map_path(v: str, mappings: list[tuple[str, str]]) -> str | None:
    for old, new in mappings:
        if _under(v, old):
            return new + v[len(old) :]
    return None


def rewrite_config_paths(
    files_dir: Path, old_home: str, new_home: str, mappings: list[tuple[str, str]] | None = None
) -> tuple[list[str], list[str]]:
    """Replace the source home prefix in the YAML files (config, agents, ``data/*.yaml``) and apply the
    ``--rewrite-home`` pairs to paths outside the instance folder (config, agents, agents_dynamic).
    Returns ``(rewritten, warnings)``; other absolute paths (offsite disk_path, ...) are only flagged."""
    maps = mappings or []
    rewritten: list[str] = []
    warnings: list[str] = []
    for f, k, v in config_paths(files_dir):
        mapped = _map_path(v, maps) if f in MAPPING_FILES else None
        if old_home and _under(v, old_home):
            rewritten.append(f"{f}: {k}")
        elif mapped is not None:
            rewritten.append(f"{f}: {k} ({v} -> {mapped})")
        else:
            warnings.append(f"{f}: {k} = {v} (absolute path outside the old instance folder; fix by hand)")
    for f in yaml_files(files_dir):
        p = files_dir / f
        text = orig = p.read_text(encoding="utf-8")
        if old_home and old_home != new_home:
            text = text.replace(old_home, new_home)
        if f in MAPPING_FILES:
            for old, new in maps:
                text = re.sub(re.escape(old) + r"(?=[/\\\"'\s,\]}]|$)", lambda _m, n=new: n, text)
        if text != orig:
            p.write_text(text, encoding="utf-8")
    return rewritten, warnings


def state_cache_warnings(files_dir: Path, olds: list[str]) -> list[str]:
    """``data/*_state.json`` caches that still mention an old machine path (left untouched)."""
    out: list[str] = []
    data = files_dir / "data"
    if not data.is_dir():
        return out
    for p in sorted(data.glob("*_state.json")):
        try:
            text = p.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if any(o and o in text for o in olds):
            out.append(
                f"data/{p.name} mentions an old machine path (cache, left untouched; it refreshes itself)"
            )
    return out


# --- symlinks --------------------------------------------------------------------------------------------


def plan_links(
    links: list[dict[str, str]],
    base: Path,
    root: Path,
    old_home: str,
    new_home: str,
    mappings: list[tuple[str, str]] | None = None,
) -> tuple[list[tuple[str, str]], list[str], list[str]]:
    """``(to_create, lines, warnings)``. A link is recreated when its target resolves under ``root``
    (the instance itself, the shared folder, ...); otherwise the exact ``ln -s`` is printed."""
    ok: list[tuple[str, str]] = []
    lines: list[str] = []
    warns: list[str] = []
    root_n = Path(os.path.normpath(root))
    for ln in links:
        rel, tgt = str(ln.get("path", "")), str(ln.get("target", ""))
        if not rel or rel.startswith("/") or ".." in Path(rel).parts or not tgt:
            raise TransferError(f"unsafe link in manifest: {rel!r}")
        if _abs_path(tgt):
            if old_home and _under(tgt, old_home):
                tgt = new_home.rstrip("/\\") + tgt[len(old_home.rstrip("/\\")) :]
            else:
                tgt = _map_path(tgt, mappings or []) or tgt
            resolved = Path(os.path.normpath(tgt))
        else:
            resolved = Path(os.path.normpath(base / Path(rel).parent / tgt))
        dest = base / rel
        if resolved.is_relative_to(root_n):
            ok.append((rel, tgt))
            note = "" if resolved.exists() else " (target not there yet; unpack the shared folder too)"
            lines.append(f"link: {rel} -> {tgt}{note}")
        else:
            warns.append(f"link {rel} -> {tgt} points outside {root}; recreate by hand: ln -s {tgt} {dest}")
    return ok, lines, warns


def create_links(base: Path, links: list[tuple[str, str]]) -> list[str]:
    out: list[str] = []
    for rel, tgt in links:
        p = base / rel
        if p.is_symlink() or p.exists():
            out.append(f"WARNING: link {rel} not created: a file is already there")
            continue
        try:
            p.parent.mkdir(parents=True, exist_ok=True)
            os.symlink(tgt, p)
        except OSError as e:
            out.append(f"WARNING: link {rel} not created ({type(e).__name__}); ln -s {tgt} {p}")
    return out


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


def _load_yaml(p: Path) -> Any:
    try:
        return yaml.safe_load(p.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError):
        return None


def _agents(files_dir: Path) -> list[tuple[str, dict]]:
    out: list[tuple[str, dict]] = []
    for f in ("agents.yaml", "data/agents_dynamic.yaml"):
        data = _load_yaml(files_dir / f)
        block = data.get("agents") if isinstance(data, dict) else None
        if isinstance(block, dict):
            out += [(str(k), v) for k, v in block.items() if isinstance(v, dict)]
        elif isinstance(block, list):
            out += [(str(v.get("name", "?")), v) for v in block if isinstance(v, dict)]
    return out


def _find_key(node: Any, key: str, path: str = "") -> list[tuple[str, Any]]:
    out: list[tuple[str, Any]] = []
    if isinstance(node, dict):
        for k, v in node.items():
            p = f"{path}.{k}" if path else str(k)
            if k == key:
                out.append((p, v))
            out += _find_key(v, key, p)
    elif isinstance(node, list):
        for i, v in enumerate(node):
            out += _find_key(v, key, f"{path}[{i}]")
    return out


def doctor_hints(files_dir: Path) -> list[str]:
    """HINT lines for what the tool cannot carry (never failures)."""
    out: list[str] = []
    cfg = _load_yaml(files_dir / "config.yaml")
    cfg = cfg if isinstance(cfg, dict) else {}
    mcp_agents = []
    for name, a in _agents(files_dir):
        if a.get("mcp_servers"):
            mcp_agents.append(name)
        p = a.get("path")
        if isinstance(p, str) and _abs_path(p) and not Path(p).expanduser().exists():
            out.append(f"HINT: agent '{name}': folder {p} does not exist here (clone/copy it or fix `path:`)")
    if mcp_agents:
        out.append(
            "HINT: agents naming mcp_servers: "
            + ", ".join(mcp_agents)
            + ". Register those servers with Claude Code on this machine: `claude mcp add ...` run "
            "inside each agent's project folder. Wrapper scripts, Node and Keychain items are not moved."
        )
    for path, v in _find_key(cfg, "password_keychain"):
        if v:
            out.append(
                f"HINT: config {path} reads the macOS Keychain; there is none here, set the secret "
                "another way (file backend / .env) and change the setting"
            )
    url = (cfg.get("dashboard") or {}).get("public_url") if isinstance(cfg.get("dashboard"), dict) else None
    if url:
        out.append(
            f"HINT: dashboard.public_url is {url}: probably the source machine; set this machine's name"
        )
    off = (cfg.get("backup") or {}).get("offsite") if isinstance(cfg.get("backup"), dict) else None
    for k, v in absolute_paths(off):
        if not Path(v).expanduser().exists():
            out.append(f"HINT: backup.offsite {k} = {v} does not exist here")
    return out


def tailscale_hints(entries: list[tuple[str, int]]) -> list[str]:
    return [
        f"HINT: tailscale serve for '{n}': tailscale serve --bg --https={p} http://127.0.0.1:{p}"
        for n, p in entries
        if p
    ]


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
    rewrite_home: list[str] | None = None,
) -> UnpackReport:
    maps = parse_rewrite_home(rewrite_home)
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
        if man.get("kind") == "root":
            raise TransferError("this is a root archive (shared data + registry): use `migrate unpack-root`")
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
        old_home = str(man.get("source_home", ""))
        rewritten, warns = rewrite_config_paths(files_dir, old_home, str(target), maps)
        rep.lines += [f"rewrite path: {r}" for r in rewritten]
        rep.lines += [f"WARNING: {w}" for w in warns]
        olds = [old_home] + [o for o, _ in maps]
        rep.lines += [f"WARNING: {w}" for w in state_cache_warnings(files_dir, olds)]
        links, link_lines, link_warns = plan_links(
            man.get("links", []), target, root, old_home, str(target), maps
        )
        rep.lines += link_lines + [f"WARNING: {w}" for w in link_warns]
        rep.lines += doctor_hints(files_dir)
        rep.lines += [f"features: {f}" for f in _features_unavailable(files_dir, platform)]
        rep.problems += verify_dbs(man, files_dir)
        if rep.problems or not apply:
            if not apply:
                from .registry import load as _load_registry

                known = [(i.name, i.port) for i in _load_registry(root) if i.name != name]
                rep.lines += tailscale_hints(known + [(name, _config_port(files_dir))])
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
        rep.lines += create_links(target, links)
        rep.lines.append(_register(man, name, root, target))
        from .registry import load as _load_registry

        rep.lines += tailscale_hints([(i.name, i.port) for i in _load_registry(root)])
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


# --- root: shared data + registry -------------------------------------------------------------------------

SHARED_SKIP = ("locks",)


def pack_root(root: Path, out: Path) -> dict[str, Any]:
    """Archive ``<root>/shared/`` (without ``locks/``) plus the ``admin:`` / ``shared:`` settings and every
    instance's registry entry of ``instances.yaml``. No secrets, so never encrypted."""
    from .registry import load, load_admin, load_shared

    root = root.resolve()
    shared = root / "shared"
    if out.name.endswith(".age"):
        raise TransferError("a root archive holds no secrets and is not encrypted")
    if not shared.is_dir() and not load(root):
        raise TransferError(f"{root} has no shared folder and no instances.yaml")
    rels, links = _walk(shared, SHARED_SKIP) if shared.is_dir() else ([], [])
    with tempfile.TemporaryDirectory(prefix="pack-root-") as t:
        stage = Path(t) / "stage"
        files, counts = _stage_files(shared, rels, stage)
        manifest = {
            "format": 1,
            "kind": "root",
            "version": __version__,
            "created": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "source_platform": os_name(None),
            "source_machine": _platform.machine(),
            "instance": "shared",
            "source_home": str(shared),
            "source_root": str(root),
            "files": files,
            "links": links,
            "secret_files": [],
            "row_counts": counts,
            "registry_root": {
                "admin": load_admin(root),
                "shared": load_shared(root),
                "instances": [
                    {k: v for k, v in i.__dict__.items() if v not in ("", None)} for i in load(root)
                ],
            },
        }
        plain = _write_archive(t, stage, manifest)
        out.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(plain, out)
    return manifest


def merge_registry(root: Path, incoming: dict[str, Any], *, force: bool) -> tuple[Any, list[str], list[str]]:
    """``(plan, lines, clashes)``: what ``unpack-root`` writes into this machine's ``instances.yaml``.
    Existing instance entries are kept; a clash of ``admin:`` or a ``shared:`` feature is a problem
    unless ``force`` (then the archive wins)."""
    from .registry import Instance, load, load_admin, load_shared, next_free_port

    items = load(root)
    admin = load_admin(root)
    shared = {k: list(v) for k, v in load_shared(root).items()}
    lines: list[str] = []
    clashes: list[str] = []
    in_admin = str(incoming.get("admin") or "")
    if in_admin and in_admin != admin:
        if admin:
            clashes.append(f"admin: here '{admin}', archive '{in_admin}'")
        if not admin or force:
            admin = in_admin
            lines.append(f"registry: admin set to '{in_admin}'")
    for feat, names in (incoming.get("shared") or {}).items():
        names = [str(n) for n in names]
        cur = shared.get(feat)
        if cur is None or cur == names:
            if cur is None:
                lines.append(f"registry: shared.{feat} = {names}")
            shared[feat] = names
        else:
            clashes.append(f"shared.{feat}: here {cur}, archive {names}")
            if force:
                shared[feat] = names
                lines.append(f"registry: shared.{feat} replaced by {names} (--force-registry)")
    have = {i.name for i in items}
    for e in incoming.get("instances") or []:
        name = str(e.get("name", ""))
        if not valid_name(name):
            continue
        if name in have:
            lines.append(f"registry: instance '{name}' already here (kept)")
            continue
        port = int(e.get("port") or 0)
        if not port or any(i.port == port for i in items):
            port = next_free_port(items)
            lines.append(f"WARNING: registry: '{name}' port from the archive is taken here; using {port}")
        items.append(
            Instance(
                name=name,
                port=port,
                color=str(e.get("color") or ""),
                enabled=bool(e.get("enabled", True)),
                person=str(e.get("person") or ""),
                role=str(e.get("role") or ""),
            )
        )
        lines.append(f"registry: instance '{name}' added (port {port})")
    return (items, shared, admin), lines, clashes


def unpack_root(
    archive: Path,
    root: Path,
    *,
    apply: bool = False,
    force_registry: bool = False,
    rewrite_home: list[str] | None = None,
) -> UnpackReport:
    """Restore ``shared/`` under ``root`` and merge the registry settings (dry run unless ``apply``)."""
    from .registry import save

    maps = parse_rewrite_home(rewrite_home)
    target = root / "shared"
    rep = UnpackReport("shared", target)
    root.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix=".shared.migrate-", dir=root))
    try:
        man = rep.manifest = _extract(archive, stage, None, None)
        files_dir = stage / "files"
        files_dir.mkdir(exist_ok=True)
        if man.get("kind") != "root":
            raise TransferError("not a root archive (made by `migrate pack-root`)")
        rep.problems += verify_files(man, files_dir)
        if rep.problems:
            return rep
        size = sum(p.stat().st_size for p in files_dir.rglob("*") if p.is_file())
        rep.lines.append(
            f"archive: shared data + registry from {man.get('source_platform')}, "
            f"{len(man.get('files', {}))} files, {size // 1024} KiB"
        )
        rep.lines.append(
            f"target: {target}" + (" (exists: moved to shared.pre-migrate-<time>)" if target.exists() else "")
        )
        if shutil.disk_usage(root).free < size * 2:
            rep.problems.append("not enough free space")
        links, link_lines, link_warns = plan_links(
            man.get("links", []), target, root, str(man.get("source_home", "")), str(target), maps
        )
        rep.lines += link_lines + [f"WARNING: {w}" for w in link_warns]
        rep.problems += verify_dbs(man, files_dir)
        plan, reg_lines, clashes = merge_registry(root, man.get("registry_root") or {}, force=force_registry)
        rep.lines += reg_lines
        for c in clashes:
            if force_registry:
                rep.lines.append(f"WARNING: registry clash resolved by --force-registry: {c}")
            else:
                rep.problems.append(f"registry clash (use --force-registry to take the archive's): {c}")
        if rep.problems or not apply:
            return rep
        final = stage.parent / f".shared.new-{_stamp()}"
        files_dir.rename(final)
        if target.exists():
            rep.saved = root / f"shared.pre-migrate-{_stamp()}"
            target.rename(rep.saved)
        final.rename(target)
        (target / "locks").mkdir(exist_ok=True)
        rep.lines += create_links(target, links)
        items, shared, admin = plan
        save(items, root, shared=shared, admin=admin)
        rep.applied = True
        rep.lines.append(f"restored to {target}" + (f"; previous kept at {rep.saved}" if rep.saved else ""))
        rep.lines.append("registry written; instances are unpacked separately (`migrate unpack`)")
        return rep
    finally:
        shutil.rmtree(stage, ignore_errors=True)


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


__all__ = [
    "TransferError",
    "pack",
    "unpack",
    "pack_root",
    "unpack_root",
    "rollback",
    "default_doctor",
    "UnpackReport",
]
