"""File library: copies of inbox files under `<root>/<category>/<YYYY-MM-DD>_<slug>.<ext>`, indexed in
SQLite (table `library` in state.db). Deleted files go to `<root>/.trash` and are purged later."""

from __future__ import annotations

import hashlib
import mimetypes
import re
import shutil
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from personal_claude_assistant.util.db import connect as locked_connect

CATEGORIES = ("documents", "thesis", "letters", "receipts", "contracts", "photos", "learning", "other")
TRASH = ".trash"
MAX_SUMMARY = 300
MAX_TITLE = 120
MAX_TAGS = 12
TEXT_EXTS = (".md", ".txt", ".csv", ".json")
MAX_TEXT_BYTES = 200 * 1024
WRITE_MODES = ("create", "overwrite", "append")
DAY = 86400.0
UNSET: Any = object()
_BACKUP_PATH = re.compile(r"/\d+_\d{8}-\d{6}")

_INBOX_PREFIX = re.compile(r"^\d{8}-\d{6}_[0-9a-f]{6}_")
_SECRET_NAME = re.compile(
    r"(^|[._-])env($|[._-])|\.(pem|p12|pfx|kdbx|keystore|jks|gpg|ovpn)$|^id_(rsa|dsa|ecdsa|ed25519)"
    r"|credentials[^/]*\.json$|client_secret|^token[^/]*\.json$|(^|[._])(netrc|npmrc|pypirc|htpasswd)$",
    re.IGNORECASE,
)
_SECRET_TEXT = re.compile(
    rb"-----BEGIN [A-Z ]*PRIVATE KEY-----|\bAKIA[0-9A-Z]{16}\b|\bsk-[A-Za-z0-9_-]{20,}"
    rb"|^\s*[A-Z][A-Z0-9_]*(SECRET|TOKEN|PASSWORD|API_KEY)[A-Z0-9_]*\s*=\s*\S",
    re.MULTILINE,
)


class LibraryError(ValueError):
    """A request that can't be satisfied (message is shown to Jarvis)."""


@dataclass
class Entry:
    id: int
    title: str
    category: str
    tags: list[str]
    summary: str
    filename: str
    mime: str
    size: int
    sha256: str
    source: str | None
    created_at: str
    path: str
    """Relative to the library root."""
    deleted_at: float | None = None

    def line(self) -> str:
        tags = f" [{', '.join(self.tags)}]" if self.tags else ""
        return f"#{self.id} {self.title} ({self.category}, {self.created_at[:10]}){tags}"


def original_name(path: Path) -> str:
    """The user's file name (inbox files carry a timestamp/random prefix)."""
    return _INBOX_PREFIX.sub("", path.name)


def looks_secret(path: Path) -> bool:
    """Key files, .env files and files whose start contains credentials."""
    if _SECRET_NAME.search(original_name(path)):
        return True
    try:
        with path.open("rb") as fh:
            head = fh.read(64 * 1024)
    except OSError:
        return False
    return bool(_SECRET_TEXT.search(head))


def slug(text: str, max_len: int = 60) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", text.lower().translate(str.maketrans("äöüß", "aous"))).strip("-")
    return s[:max_len].strip("-") or "file"


def category_name(value: str | None) -> str:
    c = slug(value or "", 32)
    return "other" if c == "file" else c


def _tags(value: Any) -> list[str]:
    if isinstance(value, str):
        value = value.split(",")
    out: list[str] = []
    for t in value or []:
        t = " ".join(str(t).split()).lower()[:30]
        if t and t not in out:
            out.append(t)
    return out[:MAX_TAGS]


def _title(value: str) -> str:
    t = " ".join(str(value or "").split())[:MAX_TITLE]
    if not t:
        raise LibraryError("Give a title.")
    return t


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


_COLS = (
    "id, title, category, tags, summary, filename, mime, size, sha256, source, created_at, path, deleted_at"
)


class LibraryStore:
    def __init__(self, db_path: Path, root: Path, clock: Callable[[], float] = time.time) -> None:
        db_path.parent.mkdir(parents=True, exist_ok=True)
        self.root = root
        self.clock = clock
        self.vault: Any = None
        """`VaultStore` when the vault is on (names only for Jarvis; see library/vault.py)."""
        self._db = locked_connect(db_path)
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute(
            """CREATE TABLE IF NOT EXISTS library (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                category TEXT NOT NULL,
                tags TEXT NOT NULL DEFAULT '',
                summary TEXT NOT NULL DEFAULT '',
                filename TEXT NOT NULL,
                mime TEXT NOT NULL,
                size INTEGER NOT NULL,
                sha256 TEXT NOT NULL,
                source TEXT NULL,
                created_at TEXT NOT NULL,
                path TEXT NOT NULL,
                deleted_at REAL NULL
            )"""
        )
        self._db.execute("CREATE INDEX IF NOT EXISTS library_sha ON library (sha256)")
        self._db.commit()

    # ---- helpers -------------------------------------------------------------

    def _row(self, r: tuple) -> Entry:
        tags = [t for t in (r[3] or "").split(",") if t]
        return Entry(r[0], r[1], r[2], tags, r[4], r[5], r[6], r[7], r[8], r[9], r[10], r[11], r[12])

    def abspath(self, e: Entry) -> Path:
        return self.root / e.path

    def _dest(self, category: str, title: str, ext: str) -> Path:
        day = datetime.fromtimestamp(self.clock()).strftime("%Y-%m-%d")
        folder = self.root / category
        base = f"{day}_{slug(title)}"
        dest = folder / f"{base}{ext}"
        n = 2
        while dest.exists():
            dest = folder / f"{base}-{n}{ext}"
            n += 1
        return dest

    def _rel(self, p: Path) -> str:
        return p.relative_to(self.root).as_posix()

    # ---- queries -------------------------------------------------------------

    def get(self, entry_id: int, include_deleted: bool = False) -> Entry | None:
        r = self._db.execute(f"SELECT {_COLS} FROM library WHERE id = ?", (entry_id,)).fetchone()
        if r is None:
            return None
        e = self._row(r)
        return e if include_deleted or e.deleted_at is None else None

    def by_hash(self, sha: str) -> Entry | None:
        r = self._db.execute(
            f"SELECT {_COLS} FROM library WHERE sha256 = ? AND deleted_at IS NULL ORDER BY id LIMIT 1", (sha,)
        ).fetchone()
        return self._row(r) if r else None

    def list(self, category: str | None = None, limit: int = 20) -> list[Entry]:
        sql = f"SELECT {_COLS} FROM library WHERE deleted_at IS NULL"
        params: list[Any] = []
        if category:
            sql += " AND category = ?"
            params.append(category_name(category))
        sql += " ORDER BY created_at DESC, id DESC LIMIT ?"
        params.append(max(1, min(int(limit), 200)))
        return [self._row(r) for r in self._db.execute(sql, params)]

    def categories(self) -> dict[str, int]:
        rows = self._db.execute(
            "SELECT category, COUNT(*) FROM library WHERE deleted_at IS NULL"
            " GROUP BY category ORDER BY 2 DESC"
        )
        return dict(rows.fetchall())

    def find(self, query: str, category: str | None = None, limit: int = 10) -> list[Entry]:
        """Every word must match title, tags, summary or filename; title/tag hits rank first, then newest."""
        words = [w.lower() for w in query.split() if w.strip()][:8]
        if not words:
            return self.list(category, limit)
        fields = "lower(title || ' ' || tags || ' ' || summary || ' ' || filename)"
        sql = f"SELECT {_COLS} FROM library WHERE deleted_at IS NULL"
        params: list[Any] = []
        for w in words:
            sql += f" AND {fields} LIKE ? ESCAPE '\\'"
            params.append("%" + w.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%")
        if category:
            sql += " AND category = ?"
            params.append(category_name(category))
        hits = [self._row(r) for r in self._db.execute(sql, params)]

        def score(e: Entry) -> int:
            title, tags = e.title.lower(), " ".join(e.tags)
            return sum(3 * (w in title) + 2 * (w in tags) for w in words)

        hits.sort(key=lambda e: (e.created_at, e.id), reverse=True)
        hits.sort(key=score, reverse=True)  # stable: newest first within a score
        return hits[: max(1, min(int(limit), 50))]

    # ---- changes -------------------------------------------------------------

    def save(
        self,
        src: Path,
        title: str,
        category: str | None = None,
        tags: Any = None,
        summary: str = "",
        source: str | None = None,
    ) -> tuple[Entry, bool]:
        """Copy `src` into the library; returns (entry, created). Same content -> the existing entry."""
        if looks_secret(src):
            raise LibraryError("That looks like a secret (key, token or .env file); not saved.")
        sha = _sha256(src)
        if existing := self.by_hash(sha):
            return existing, False
        title = _title(title)
        cat = category_name(category)
        dest = self._dest(cat, title, src.suffix.lower())
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dest)
        return self._insert(dest, original_name(src), title, cat, tags, summary, source, sha), True

    def save_path(
        self,
        src: Path,
        title: str,
        category: str | None = "reports",
        tags: Any = None,
        summary: str = "",
        source: str | None = None,
    ) -> tuple[Entry, bool]:
        """Register a file the app wrote itself (not from the inbox): a file inside the library root is
        indexed in place, any other is copied in. Same content -> the existing entry."""
        try:
            real = src.resolve(strict=True)
        except (OSError, RuntimeError):
            raise LibraryError(f"{src.name}: not found.") from None
        if not real.is_file():
            raise LibraryError(f"{src.name}: not a file.")
        root = self.root.resolve()
        if not real.is_relative_to(root) or real.is_relative_to(root / TRASH):
            return self.save(real, title, category, tags, summary, source)
        if looks_secret(real):
            raise LibraryError("That looks like a secret (key, token or .env file); not saved.")
        sha = _sha256(real)
        if existing := self.by_hash(sha):
            return existing, False
        title = _title(title)
        cat = category_name(category)
        return self._insert(real, real.name, title, cat, tags, summary, source, sha), True

    def _insert(
        self,
        dest: Path,
        name: str,
        title: str,
        cat: str,
        tags: Any,
        summary: str,
        source: str | None,
        sha: str,
    ) -> Entry:
        cur = self._db.execute(
            """INSERT INTO library (title, category, tags, summary, filename, mime, size, sha256, source,
               created_at, path) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                title,
                cat,
                ",".join(_tags(tags)),
                " ".join(str(summary or "").split())[:MAX_SUMMARY],
                name,
                mimetypes.guess_type(name)[0] or "application/octet-stream",
                dest.stat().st_size,
                sha,
                source,
                datetime.fromtimestamp(self.clock(), UTC).isoformat(timespec="seconds"),
                dest.resolve().relative_to(self.root.resolve()).as_posix(),
            ),
        )
        self._db.commit()
        entry = self.get(int(cur.lastrowid or 0))
        assert entry is not None
        return entry

    # ---- text files written by Jarvis ---------------------------------------------

    def text_name(self, name: str) -> str:
        """Slugged file name `<slug><ext>` (default .md); path parts and odd extensions are refused."""
        raw = str(name or "").strip()
        if not raw or "/" in raw or "\\" in raw or ".." in raw or "\0" in raw:
            raise LibraryError("Name must be a plain file name (no folders, no '..').")
        stem, dot, ext = raw.rpartition(".")
        if not dot:
            stem, ext = raw, "md"
        ext = "." + ext.lower()
        if ext not in TEXT_EXTS:
            raise LibraryError(f"Only text files ({', '.join(TEXT_EXTS)}) can be written.")
        return f"{slug(stem)}{ext}"

    def find_text(self, category: str, name: str) -> Entry | None:
        rel = f"{category_name(category)}/{self.text_name(name)}"
        r = self._db.execute(
            f"SELECT {_COLS} FROM library WHERE path = ? AND deleted_at IS NULL ORDER BY id LIMIT 1", (rel,)
        ).fetchone()
        return self._row(r) if r else None

    def write_text(
        self,
        category: str,
        name: str,
        content: str,
        mode: str = "create",
        title: Any = None,
        tags: Any = None,
    ) -> tuple[Entry, str]:
        """Create, overwrite (old version goes to the trash) or append to a text file in the library."""
        if mode not in WRITE_MODES:
            raise LibraryError(f"mode must be one of {', '.join(WRITE_MODES)}.")
        content = str(content or "")
        fname = self.text_name(name)
        cat = category_name(category)
        folder = (self.root / cat).resolve()
        if not folder.is_relative_to(self.root.resolve()) or cat.startswith("."):
            raise LibraryError("Bad category.")
        dest = folder / fname
        if dest.is_symlink():
            raise LibraryError("Refusing to write through a symlink.")
        if _SECRET_TEXT.search(content.encode()):
            raise LibraryError("That looks like a secret (key, token or password); not written.")
        existing = self.find_text(cat, fname)
        exists = dest.exists()
        if exists and existing is None:
            raise LibraryError(f"{cat}/{fname} exists but is not a library entry; pick another name.")
        if mode == "create" and exists:
            raise LibraryError(f"{cat}/{fname} already exists; use mode append or overwrite.")
        if mode == "append" and exists:
            old = dest.read_text(encoding="utf-8", errors="replace")
            sep = "" if not old or old.endswith("\n") else "\n"
            content = old + sep + content
        data = content.encode()
        if len(data) > MAX_TEXT_BYTES:
            raise LibraryError(f"Too large ({len(data) // 1024} KB; max {MAX_TEXT_BYTES // 1024} KB).")
        sha = hashlib.sha256(data).hexdigest()
        if mode == "overwrite" and exists and existing is not None:
            self._backup(existing, dest)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)
        if existing is None:
            t = " ".join(str(title or "").split()) or fname.rsplit(".", 1)[0].replace("-", " ")
            return self._insert(dest, fname, _title(t), cat, tags, "", None, sha), "created"
        sets: dict[str, Any] = {"size": len(data), "sha256": sha}
        if title:
            sets["title"] = _title(title)
        if tags:
            sets["tags"] = ",".join(_tags(tags))
        cols = ", ".join(f"{k} = ?" for k in sets)
        self._db.execute(f"UPDATE library SET {cols} WHERE id = ?", (*sets.values(), existing.id))
        self._db.commit()
        out = self.get(existing.id)
        assert out is not None
        return out, "appended" if mode == "append" else "overwritten"

    def _backup(self, e: Entry, path: Path) -> None:
        """Keep the current version in the trash as its own (already deleted) row; purged like the rest."""
        trash = self.root / TRASH
        trash.mkdir(parents=True, exist_ok=True)
        stamp = datetime.fromtimestamp(self.clock()).strftime("%Y%m%d-%H%M%S")
        dest = trash / f"{e.id}_{stamp}_{path.name}"
        n = 2
        while dest.exists():
            dest = trash / f"{e.id}_{stamp}-{n}_{path.name}"
            n += 1
        shutil.copy2(path, dest)
        self._db.execute(
            """INSERT INTO library (title, category, tags, summary, filename, mime, size, sha256, source,
               created_at, path, deleted_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                e.title, e.category, ",".join(e.tags), e.summary, e.filename, e.mime, e.size, e.sha256,
                e.source, e.created_at, self._rel(dest), self.clock(),
            ),
        )  # fmt: skip
        self._db.commit()

    def read_text(self, e: Entry, max_chars: int = 20000) -> str:
        """Text of a text library file; binary files are refused."""
        p = self.abspath(e)
        if p.suffix.lower() not in TEXT_EXTS:
            raise LibraryError(f"{e.filename} is not a text file ({e.mime}); can't read it.")
        try:
            raw = p.read_bytes()
            body = raw.decode("utf-8")
        except UnicodeDecodeError:
            raise LibraryError(f"{e.filename} is not valid UTF-8 text.") from None
        except OSError as err:
            raise LibraryError(str(err)) from None
        n = max(1, int(max_chars))
        return body if len(body) <= n else body[:n] + f"\n[... truncated, {len(body)} chars total]"

    def update(
        self,
        entry_id: int,
        title: Any = UNSET,
        category: Any = UNSET,
        tags: Any = UNSET,
        summary: Any = UNSET,
    ) -> Entry:
        """Change metadata; a new category moves the file into that folder."""
        e = self.get(entry_id)
        if e is None:
            raise LibraryError(f"No file #{entry_id}.")
        sets: dict[str, Any] = {}
        if title is not UNSET and title is not None:
            sets["title"] = _title(title)
        if tags is not UNSET and tags is not None:
            sets["tags"] = ",".join(_tags(tags))
        if summary is not UNSET and summary is not None:
            sets["summary"] = " ".join(str(summary).split())[:MAX_SUMMARY]
        if category is not UNSET and category is not None:
            cat = category_name(category)
            if cat != e.category:
                old = self.abspath(e)
                dest = self.root / cat / old.name
                n = 2
                while dest.exists():
                    dest = self.root / cat / f"{old.stem}-{n}{old.suffix}"
                    n += 1
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(old, dest)
                sets["category"], sets["path"] = cat, self._rel(dest)
        if sets:
            cols = ", ".join(f"{k} = ?" for k in sets)
            self._db.execute(f"UPDATE library SET {cols} WHERE id = ?", (*sets.values(), entry_id))
            self._db.commit()
        out = self.get(entry_id)
        assert out is not None
        return out

    def delete(self, entry_id: int) -> Entry:
        """Move the file to the trash (purged after `purge_trash` days)."""
        e = self.get(entry_id)
        if e is None:
            raise LibraryError(f"No file #{entry_id}.")
        trash = self.root / TRASH
        trash.mkdir(parents=True, exist_ok=True)
        old = self.abspath(e)
        dest = trash / f"{e.id}_{old.name}"
        if old.exists():
            shutil.move(old, dest)
        self._db.execute(
            "UPDATE library SET deleted_at = ?, path = ? WHERE id = ?", (self.clock(), self._rel(dest), e.id)
        )
        self._db.commit()
        return e

    def all_entries(self) -> list[Entry]:
        """Every live entry, newest first (the unified Files listing filters/sorts it in memory)."""
        sql = f"SELECT {_COLS} FROM library WHERE deleted_at IS NULL ORDER BY created_at DESC, id DESC"
        return [self._row(r) for r in self._db.execute(sql)]

    def trash_entries(self) -> list[Entry]:
        """Deleted files that can still be restored (not the automatic version backups), newest first."""
        sql = f"SELECT {_COLS} FROM library WHERE deleted_at IS NOT NULL ORDER BY deleted_at DESC, id DESC"
        return [e for e in (self._row(r) for r in self._db.execute(sql)) if not _BACKUP_PATH.search(e.path)]

    def restore(self, entry_id: int) -> Entry:
        """Take a trashed file back into its category folder."""
        e = self.get(entry_id, include_deleted=True)
        if e is None or e.deleted_at is None or _BACKUP_PATH.search(e.path):
            raise LibraryError(f"No trashed file #{entry_id}.")
        src = self.abspath(e)
        name = re.sub(rf"^{e.id}_", "", src.name)
        dest = self.root / e.category / name
        n = 2
        while dest.exists():
            dest = self.root / e.category / f"{Path(name).stem}-{n}{Path(name).suffix}"
            n += 1
        dest.parent.mkdir(parents=True, exist_ok=True)
        if src.exists():
            shutil.move(src, dest)
        self._db.execute(
            "UPDATE library SET deleted_at = NULL, path = ? WHERE id = ?", (self._rel(dest), entry_id)
        )
        self._db.commit()
        out = self.get(entry_id)
        assert out is not None
        return out

    def empty_trash(self) -> int:
        """Drop everything in the trash for good (files and rows); returns how many entries."""
        return self.purge_trash(days=-1)

    def trash_bytes(self) -> int:
        row = self._db.execute("SELECT COALESCE(SUM(size), 0) FROM library WHERE deleted_at IS NOT NULL")
        return int(row.fetchone()[0])

    def purge_trash(self, days: float = 30) -> int:
        """Drop trashed entries (file and row) older than `days`; returns how many."""
        cutoff = self.clock() - days * DAY
        rows = self._db.execute(
            "SELECT id, path FROM library WHERE deleted_at IS NOT NULL AND deleted_at < ?", (cutoff,)
        ).fetchall()
        trash = (self.root / TRASH).resolve()
        for entry_id, rel in rows:
            p = (self.root / rel).resolve()
            if p.is_relative_to(trash):
                p.unlink(missing_ok=True)
            self._db.execute("DELETE FROM library WHERE id = ?", (entry_id,))
        self._db.commit()
        return len(rows)

    def resolve(self, ref: str) -> Path | None:
        """A library id ("12", "#12") or a path inside the library (not the trash) -> the file, else None."""
        ref = ref.strip()
        if re.fullmatch(r"#?\d+", ref):
            e = self.get(int(ref.lstrip("#")))
            return self.abspath(e).resolve() if e else None
        root = self.root.resolve()
        p = Path(ref).expanduser()
        if not p.is_absolute():
            parts = p.parts
            if root.name in parts:  # e.g. "data/library/thesis/x.pdf" or "library/thesis/x.pdf"
                p = Path(*parts[parts.index(root.name) + 1 :])
            p = root / p
        try:
            p = p.resolve(strict=True)
        except (OSError, RuntimeError):
            return None
        if not p.is_relative_to(root) or p.is_relative_to(root / TRASH) or not p.is_file():
            return None
        return p
