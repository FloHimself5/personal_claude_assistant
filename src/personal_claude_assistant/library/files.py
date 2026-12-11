"""The unified Files library: one listing over every source that has a file (library entries, scanned letters,
receipts, contracts, vault names), a local SQLite FTS5 index over names and text, thumbnails and actions.

Everything stays on this machine. Sources are read through their own stores (read-only adapters); actions
on a source that has no safe action are refused with a message. Vault items are always `locked`: name,
size and date only, never content (docs/vault.md)."""

from __future__ import annotations

import hashlib
import logging
import re
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

from ..util.db import connect as locked_connect
from .store import CATEGORIES, TEXT_EXTS, Entry, LibraryError, LibraryStore, category_name
from .vault import HIDDEN_NAME, VaultError

log = logging.getLogger(__name__)

KINDS = ("Letters", "Receipts", "Contracts", "Reports", "Photos", "Documents", "Learning", "Vault", "Other")
_CATEGORY_KIND = {
    "letters": "Letters",
    "paperwork": "Letters",
    "receipts": "Receipts",
    "contracts": "Contracts",
    "reports": "Reports",
    "photos": "Photos",
    "documents": "Documents",
    "thesis": "Documents",
    "learning": "Learning",
}
_KIND_CATEGORY = {
    "Letters": "letters",
    "Receipts": "receipts",
    "Contracts": "contracts",
    "Reports": "reports",
    "Photos": "photos",
    "Documents": "documents",
    "Learning": "learning",
    "Other": "other",
}
SORTS = ("date", "title", "size", "added")
MAX_PAGE = 100
THUMB_PX = 320
NEW_SCAN_DAYS = 7
MAX_INDEX_TEXT = 60_000
LOCKED_MESSAGE = "Vault files are end-to-end encrypted; only the user can open them in the app."


class FilesError(ValueError):
    """A request that can't be satisfied (shown to the user or Jarvis); `status` is the HTTP code."""

    def __init__(self, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.status = status


def kind_of_category(category: str) -> str:
    return _CATEGORY_KIND.get(category, "Other")


def parse_id(raw: Any) -> tuple[str, str]:
    """ "lib:12" / "12" / "#12" -> ("lib", "12"); "vault:<id>", "letter:3", "receipt:<id>" likewise."""
    s = str(raw or "").strip()
    if re.fullmatch(r"#?\d+", s):
        return "lib", s.lstrip("#")
    if ":" in s:
        src, key = s.split(":", 1)
        if src in ("lib", "vault", "letter", "receipt") and key:
            return src, key
    raise FilesError(f"Unknown file id {s!r}.", 404)


def _year(day: str) -> int | None:
    return int(day[:4]) if re.match(r"\d{4}", day or "") else None


@dataclass
class Item:
    id: str
    source: str
    title: str
    kind: str
    sender: str = ""
    date: str = ""
    added: str = ""
    tags: list[str] | None = None
    size: int = 0
    mime: str = ""
    filename: str = ""
    summary: str = ""
    locked: bool = False
    has_file: bool = True
    category: str = ""
    needs_attention: str | None = None
    text: str = ""
    """Extra searchable text from the source (letter summary, receipt items); never sent anywhere."""

    def json(self) -> dict[str, Any]:
        eligible = (
            self.has_file
            and not self.locked
            and (self.mime.startswith("image/") or self.mime == "application/pdf")
        )
        return {
            "id": self.id,
            "source": self.source,
            "title": self.title,
            "kind": self.kind,
            "sender": self.sender,
            "date": self.date,
            "year": _year(self.date),
            "added": self.added,
            "tags": list(self.tags or []),
            "size": self.size,
            "mime": self.mime,
            "filename": self.filename,
            "summary": self.summary,
            "locked": self.locked,
            "has_file": self.has_file,
            "category": self.category,
            "needs_attention": self.needs_attention,
            "thumbnail_url": f"/api/v1/library/{self.id}/thumbnail" if eligible else None,
            "download_url": f"/api/v1/library/{self.id}/download"
            if self.has_file and not self.locked
            else None,
        }


# ---- thumbnails --------------------------------------------------------------------------------------


def make_thumbnail(src: Path, mime: str, dest: Path, px: int = THUMB_PX) -> bool:
    """A JPEG of an image or the first page of a PDF. Pillow for images; for PDFs the first embedded image
    (scans) via pypdf, else `pdftoppm` / macOS QuickLook when present. False when nothing can render it."""
    try:
        from PIL import Image
    except ImportError:  # pragma: no cover - pillow is a dependency
        return False

    def save(img: Any) -> bool:
        img = img.convert("RGB")
        img.thumbnail((px, px))
        dest.parent.mkdir(parents=True, exist_ok=True)
        img.save(dest, "JPEG", quality=80)
        return True

    try:
        if mime.startswith("image/"):
            with Image.open(src) as img:
                return save(img)
        if mime == "application/pdf":
            import io

            from pypdf import PdfReader

            try:
                images = PdfReader(src).pages[0].images
                if images:
                    with Image.open(io.BytesIO(images[0].data)) as img:
                        return save(img)
            except Exception:  # an unreadable embedded image: try the renderers
                log.debug("files: embedded image of %s unusable", src.name)
            return _render_pdf(src, dest, px, save)
    except Exception:
        log.debug("files: no thumbnail for %s", src.name, exc_info=True)
    return False


def _render_pdf(src: Path, dest: Path, px: int, save: Callable[[Any], bool]) -> bool:
    from PIL import Image

    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp)
        if shutil.which("pdftoppm"):
            subprocess.run(
                ["pdftoppm", "-jpeg", "-f", "1", "-l", "1", "-scale-to", str(px), str(src), str(out / "p")],
                capture_output=True,
                timeout=20,
                check=False,
            )
        elif sys.platform == "darwin" and shutil.which("qlmanage"):
            subprocess.run(
                ["qlmanage", "-t", "-s", str(px), "-o", str(out), str(src)],
                capture_output=True,
                timeout=20,
                check=False,
            )
        for f in sorted(out.iterdir()):
            with Image.open(f) as img:
                return save(img)
    return False


# ---- local full-text index ---------------------------------------------------------------------------


class FilesIndex:
    """SQLite FTS5 over title, sender, tags and text; built incrementally (a changed signature re-reads one
    item), rebuilt for changed items only. Also remembers which files were opened (`seen`)."""

    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self._db = locked_connect(path)
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute(
            "CREATE VIRTUAL TABLE IF NOT EXISTS fts USING fts5(id UNINDEXED, title, sender, tags, body)"
        )
        self._db.execute("CREATE TABLE IF NOT EXISTS meta (id TEXT PRIMARY KEY, sig TEXT NOT NULL)")
        self._db.execute("CREATE TABLE IF NOT EXISTS seen (id TEXT PRIMARY KEY)")
        self._db.commit()

    def seen(self) -> set[str]:
        return {r[0] for r in self._db.execute("SELECT id FROM seen")}

    def mark_seen(self, item_id: str) -> None:
        self._db.execute("INSERT OR IGNORE INTO seen (id) VALUES (?)", (item_id,))
        self._db.commit()

    def refresh(self, items: list[Item], body_of: Callable[[Item], str]) -> int:
        """Bring the index in line with `items`; returns how many were (re)indexed."""
        known = dict(self._db.execute("SELECT id, sig FROM meta"))
        live = {i.id for i in items}
        for gone in set(known) - live:
            self._drop(gone)
        n = 0
        for it in items:
            sig = hashlib.sha1(
                "|".join(
                    [it.title, it.sender, ",".join(it.tags or []), it.summary, it.category, str(it.size)]
                ).encode()
            ).hexdigest()
            if known.get(it.id) == sig:
                continue
            self._drop(it.id)
            body = " ".join([it.summary, it.text, body_of(it)])[:MAX_INDEX_TEXT]
            self._db.execute(
                "INSERT INTO fts (id, title, sender, tags, body) VALUES (?, ?, ?, ?, ?)",
                (it.id, it.title, it.sender, " ".join(it.tags or []), body),
            )
            self._db.execute("INSERT OR REPLACE INTO meta (id, sig) VALUES (?, ?)", (it.id, sig))
            n += 1
        self._db.commit()
        return n

    def _drop(self, item_id: str) -> None:
        self._db.execute("DELETE FROM fts WHERE id = ?", (item_id,))
        self._db.execute("DELETE FROM meta WHERE id = ?", (item_id,))

    def search(self, query: str, limit: int = 200) -> list[tuple[str, str]]:
        """(id, snippet) best match first; every word must match (prefix)."""
        words = re.findall(r"\w+", query.lower())[:8]
        if not words:
            return []
        match = " AND ".join(f'"{w}"*' for w in words)
        try:
            rows = self._db.execute(
                "SELECT id, snippet(fts, 4, '[', ']', '…', 10) FROM fts WHERE fts MATCH ?"
                " ORDER BY bm25(fts, 0, 8, 4, 3, 1) LIMIT ?",
                (match, limit),
            ).fetchall()
        except Exception:
            log.debug("files: bad search %r", query, exc_info=True)
            return []
        return [(r[0], r[1] or "") for r in rows]

    def close(self) -> None:
        self._db.close()


# ---- the service -------------------------------------------------------------------------------------


class FilesService:
    def __init__(
        self,
        library: LibraryStore,
        data_dir: Path,
        paperwork: Any = None,
        contracts: Any = None,
        lidl: Any = None,
        today: Callable[[], date] = date.today,
    ) -> None:
        self.library = library
        self.paperwork, self.contracts, self.lidl = paperwork, contracts, lidl
        self.today = today
        self.index = FilesIndex(data_dir / "files_index.db")
        self.thumbs = data_dir / "thumbs"

    # -- adapters (read-only) -----------------------------------------------------------------------

    def _letters(self) -> dict[int, Any]:
        """library entry id -> Letter, plus letters without a library copy under key -letter id."""
        out: dict[int, Any] = {}
        store = getattr(self.paperwork, "store", None)
        for lt in store.letters() if store is not None else []:
            out[lt.library_id if lt.library_id else -lt.id] = lt
        return out

    def _contracts(self, letters: dict[int, Any]) -> dict[int, Any]:
        """library entry id -> Contract, via the contract's linked document."""
        by_letter = {lt.id: key for key, lt in letters.items() if key > 0}
        paths = {e.path: e.id for e in self.library.all_entries()}
        root = self.library.root.name + "/"
        out: dict[int, Any] = {}
        store = getattr(self.contracts, "store", None)
        for c in store.all(False) if store is not None else []:
            doc = (c.doc or "").strip()
            if doc.startswith("paperwork:") and doc[10:].isdigit():
                eid = by_letter.get(int(doc[10:]))
            else:
                eid = paths.get(doc[len(root) :] if doc.startswith(root) else doc)
            if eid:
                out[eid] = c
        return out

    def _attention(self, lt: Any, today: str) -> str | None:
        if lt is None or lt.action_done:
            return None
        store = self.paperwork.store
        due = store.deadlines(today, "9999-12-31", open_only=True)
        mine = [d for _, lid, d in due if lid == lt.id]
        if mine:
            return f"Deadline {mine[0].date}: {mine[0].what}".strip(": ")
        action = lt.fields.action
        if action == "payment":
            return "Payment needed"
        if action == "reply":
            return "Reply needed"
        return None

    def items(self) -> list[Item]:
        """Every file of every source, newest first."""
        today = self.today()
        iso = today.isoformat()
        seen = self.index.seen()
        letters = self._letters()
        contracts = self._contracts(letters)
        out: list[Item] = []
        for e in self.library.all_entries():
            lt, ct = letters.get(e.id), contracts.get(e.id)
            kind = kind_of_category(e.category)
            sender, day, text = "", e.created_at[:10], ""
            if lt is not None:
                f = lt.fields
                kind = "Letters" if kind in ("Other", "Documents") else kind
                sender, day = f.sender, f.date or day
                text = " ".join([f.summary, f.type, " ".join(f.references)])
            if ct is not None:
                kind = "Contracts"
                sender = ct.provider or sender
                text += f" {ct.name} {ct.provider}"
            attention = self._attention(lt, iso)
            sid = f"lib:{e.id}"
            if attention is None and sid not in seen:
                if e.category == "reports":
                    attention = "Unread report"
                elif lt is not None and (today - date.fromisoformat(e.created_at[:10])).days <= NEW_SCAN_DAYS:
                    attention = "New scan"
            out.append(
                Item(
                    sid,
                    "library",
                    e.title,
                    kind,
                    sender,
                    day,
                    e.created_at,
                    list(e.tags),
                    e.size,
                    e.mime,
                    e.filename,
                    e.summary,
                    False,
                    True,
                    e.category,
                    attention,
                    text,
                )  # fmt: skip
            )
        for key, lt in letters.items():  # letters whose library copy is gone: read-only
            if key > 0 or not (self.library.root / lt.path).is_file():
                continue
            f = lt.fields
            p = self.library.root / lt.path
            out.append(
                Item(
                    f"letter:{lt.id}",
                    "letter",
                    f"{f.sender or 'Letter'} {f.date}".strip(),
                    "Letters",
                    f.sender,
                    f.date or lt.created[:10],
                    lt.created,
                    [f.type],
                    p.stat().st_size,
                    "application/pdf",
                    p.name,
                    f.summary,
                    False,
                    True,
                    "paperwork",
                    self._attention(lt, iso),
                    " ".join(f.references),
                )  # fmt: skip
            )
        out += self._receipts()
        out += self._vault()
        return out

    def _receipts(self) -> list[Item]:
        store = getattr(self.lidl, "store", None)
        if store is None:
            return []
        out: list[Item] = []
        for rid in store.receipt_ids():
            r = store.receipt(rid)
            if r is None:
                continue
            names = " ".join(i.name for i in r.items if getattr(i, "name", ""))
            out.append(
                Item(
                    f"receipt:{r.id}",
                    "receipt",
                    f"{r.store} receipt {r.date}",
                    "Receipts",
                    r.store,
                    r.date,
                    r.date,
                    ["lidl"],
                    0,
                    "",
                    "",
                    f"{r.total_cents / 100:.2f} EUR",
                    False,
                    False,
                    "receipts",
                    None,
                    names,
                )  # fmt: skip
            )
        return out

    def _vault(self) -> list[Item]:
        vault = self.library.vault
        if vault is None or vault.config() is None:
            return []
        return [
            Item(
                f"vault:{v.id}",
                "vault",
                HIDDEN_NAME if v.hidden else v.name,
                "Vault",
                "",
                v.created_at[:10],
                v.created_at,
                [],
                v.size,
                v.mime,
                "",
                "",
                True,
                False,
                "vault",
                None,
            )  # fmt: skip
            for v in vault.list()
        ]

    def get(self, item_id: str) -> Item:
        parse_id(item_id)
        for it in self.items():
            if it.id == item_id or (item_id.isdigit() and it.id == f"lib:{item_id}"):
                return it
        src, key = parse_id(item_id)
        if src == "vault":  # "vault:<8 chars>" prefix from the chat lines
            for it in self.items():
                if it.source == "vault" and it.id.startswith(f"vault:{key}"):
                    return it
        raise FilesError("No such file.", 404)

    # -- reading ------------------------------------------------------------------------------------

    def _body(self, it: Item) -> str:
        """Local text of a file for the index (text files and a PDF's text layer); never vault content."""
        if it.source != "library" or not it.has_file:
            return ""
        e = self.library.get(int(it.id[4:]))
        if e is None:
            return ""
        p = self.library.abspath(e)
        try:
            if p.suffix.lower() in TEXT_EXTS:
                return p.read_bytes()[:200_000].decode("utf-8", "ignore")
            if p.suffix.lower() == ".pdf":
                from ..media.documents import pdf_text

                return pdf_text(p, 30_000)
        except Exception:
            log.debug("files: no text from %s", p.name, exc_info=True)
        return ""

    def refresh_index(self) -> int:
        return self.index.refresh(self.items(), self._body)

    def list(
        self,
        kind: str = "",
        sender: str = "",
        year: int | None = None,
        tag: str = "",
        q: str = "",
        sort: str = "date",
        order: str = "",
        offset: int = 0,
        limit: int = 30,
    ) -> dict[str, Any]:
        items = self.items()
        snippets: dict[str, str] = {}
        if q.strip():
            self.index.refresh(items, self._body)
            hits = self.index.search(q)
            snippets = dict(hits)
            rank = {h: i for i, (h, _) in enumerate(hits)}
            items = sorted((i for i in items if i.id in rank), key=lambda i: rank[i.id])
        if kind:
            items = [i for i in items if i.kind.lower() == kind.lower()]
        if sender:
            items = [i for i in items if i.sender.lower() == sender.lower()]
        if year is not None:
            items = [i for i in items if _year(i.date) == year]
        if tag:
            items = [i for i in items if tag.lower() in (i.tags or [])]
        if sort not in SORTS:
            raise FilesError(f"sort must be one of {', '.join(SORTS)}.")
        if not q.strip() or sort != "date":
            key = {
                "date": lambda i: (i.date, i.added),
                "added": lambda i: (i.added, i.date),
                "title": lambda i: i.title.lower(),
                "size": lambda i: i.size,
            }[sort]
            items = sorted(items, key=key, reverse=order == "desc" or (not order and sort != "title"))
        total = len(items)
        offset, limit = max(0, offset), max(1, min(limit, MAX_PAGE))
        page = items[offset : offset + limit]
        rows = []
        for i in page:
            row = i.json()
            if snippets.get(i.id):
                row["snippet"] = snippets[i.id]
            rows.append(row)
        return {"items": rows, "total": total, "offset": offset, "limit": limit}

    def facets(self) -> dict[str, Any]:
        items = self.items()

        def count(values: list[Any]) -> list[dict[str, Any]]:
            tally: dict[Any, int] = {}
            for v in values:
                if v not in ("", None):
                    tally[v] = tally.get(v, 0) + 1
            return [
                {"name": k, "count": n} for k, n in sorted(tally.items(), key=lambda kv: (-kv[1], str(kv[0])))
            ]

        kinds = count([i.kind for i in items])
        return {
            "kinds": kinds,
            "senders": count([i.sender for i in items]),
            "years": sorted(count([_year(i.date) for i in items]), key=lambda d: -d["name"]),
            "tags": count([t for i in items for t in (i.tags or [])]),
            "total": len(items),
        }

    def recents(self, limit: int = 20) -> list[dict[str, Any]]:
        items = sorted(self.items(), key=lambda i: i.added, reverse=True)
        return [i.json() for i in items[: max(1, min(limit, MAX_PAGE))]]

    def attention(self) -> list[dict[str, Any]]:
        return [i.json() for i in self.items() if i.needs_attention]

    def storage(self) -> dict[str, Any]:
        by: dict[str, list[int]] = {}
        for i in self.items():
            n = by.setdefault(i.kind, [0, 0])
            n[0] += i.size
            n[1] += 1
        kinds = [
            {"kind": k, "bytes": v[0], "count": v[1]} for k, v in sorted(by.items(), key=lambda kv: -kv[1][0])
        ]
        trash = self.library.trash_entries()
        return {
            "total_bytes": sum(k["bytes"] for k in kinds),
            "kinds": kinds,
            "trash": {"bytes": self.library.trash_bytes(), "count": len(trash)},
        }

    def trash(self) -> list[dict[str, Any]]:
        out = []
        for e in self.library.trash_entries():
            out.append(
                {
                    "id": f"lib:{e.id}",
                    "title": e.title,
                    "kind": kind_of_category(e.category),
                    "size": e.size,
                    "mime": e.mime,
                    "deleted_at": e.deleted_at,
                }
            )
        return out

    def seen(self, item_id: str) -> None:
        self.index.mark_seen(self.get(item_id).id)

    def path_of(self, item_id: str) -> tuple[Item, Path]:
        """The file on disk (library or letter copy), checked to sit inside the library."""
        it = self.get(item_id)
        if it.locked:
            raise FilesError(LOCKED_MESSAGE)
        if not it.has_file:
            raise FilesError("This item has no file (it is a record, e.g. a receipt).", 404)
        if it.source == "library":
            e = self.library.get(int(it.id[4:]))
            p = self.library.abspath(e) if e else None
        else:
            lt = self.paperwork.store.letter(int(it.id.split(":")[1]))
            p = self.library.root / lt.path if lt else None
        root = self.library.root.resolve()
        if p is None or not p.is_file() or not p.resolve().is_relative_to(root):
            raise FilesError("The file is missing on disk.", 404)
        return it, p

    def thumbnail(self, item_id: str) -> Path | None:
        it, src = self.path_of(item_id)
        st = src.stat()
        key = hashlib.sha1(f"{src}:{st.st_mtime_ns}:{st.st_size}".encode()).hexdigest()[:20]
        dest = self.thumbs / f"{key}.jpg"
        if dest.is_file() or make_thumbnail(src, it.mime, dest):
            return dest
        return None

    # -- actions ------------------------------------------------------------------------------------

    def _lib_entry(self, it: Item) -> Entry:
        e = self.library.get(int(it.id[4:])) if it.source == "library" else None
        if e is None:
            if it.source == "receipt":
                raise FilesError("Receipts are kept by the Lidl sync; change them there.")
            if it.source == "letter":
                raise FilesError("Letters are managed in Paperwork; this one has no library copy to change.")
            raise FilesError("No such file.", 404)
        return e

    def _vault_item(self, it: Item) -> Any:
        v = self.library.vault.get(it.id[6:]) if self.library.vault else None
        if v is None:
            raise FilesError("No such vault item.", 404)
        return v

    def rename(self, item_id: str, title: str) -> dict[str, Any] | None:
        it = self.get(item_id)
        if it.source == "vault":
            v = self._vault_item(it)
            if v.hidden:
                raise FilesError("This vault item's name is hidden; rename it in the app's vault.")
            try:
                self.library.vault.rename(v.id, {"name": title})
            except VaultError as err:
                raise FilesError(str(err)) from None
            return {"op": "rename", "id": it.id, "title": v.name}
        e = self._lib_entry(it)
        self.library.update(e.id, title=title)
        return {"op": "rename", "id": it.id, "title": e.title}

    def retag(self, item_id: str, tags: list[str]) -> dict[str, Any]:
        it = self.get(item_id)
        if it.locked:
            raise FilesError("Vault items have no tags.")
        e = self._lib_entry(it)
        self.library.update(e.id, tags=tags)
        return {"op": "tag", "id": it.id, "tags": list(e.tags)}

    def move(self, item_id: str, kind: str = "", category: str = "") -> dict[str, Any]:
        it = self.get(item_id)
        if it.locked:
            raise FilesError("Vault items can't be moved; the vault is its own area.")
        e = self._lib_entry(it)
        if kind:
            k = next((x for x in KINDS if x.lower() == kind.strip().lower()), None)
            if k is None or k == "Vault":
                raise FilesError(f"Kind must be one of: {', '.join(x for x in KINDS if x != 'Vault')}.")
            category = _KIND_CATEGORY[k]
        if not category:
            raise FilesError("Give a kind (or category) to move to.")
        if self._letters().get(e.id) is not None:
            raise FilesError("Scanned letters stay filed by Paperwork; rename or tag them instead.")
        self.library.update(e.id, category=category_name(category))
        return {"op": "category", "id": it.id, "category": e.category}

    def delete(self, item_id: str) -> dict[str, Any] | None:
        """Library files go to the trash (undo = restore); vault items are removed for good (None)."""
        it = self.get(item_id)
        if it.source == "vault":
            self._vault_item(it)
            self.library.vault.delete(it.id[6:])
            return None
        e = self._lib_entry(it)
        self.library.delete(e.id)
        return {"op": "restore", "id": it.id}

    def restore(self, item_id: str) -> None:
        src, key = parse_id(item_id)
        if src != "lib":
            raise FilesError("Only library files can be restored.")
        try:
            self.library.restore(int(key))
        except LibraryError as err:
            raise FilesError(str(err), 404) from None

    def empty_trash(self) -> int:
        return self.library.empty_trash()

    def apply(self, op: str, **args: Any) -> dict[str, Any] | None:
        """One change by name (autonomy handlers); returns the inverse payload or None when it has none."""
        if op == "rename":
            return self.rename(args["id"], args["title"])
        if op == "tag":
            return self.retag(args["id"], args["tags"])
        if op == "move":
            return self.move(args["id"], args.get("kind", ""), args.get("category", ""))
        if op == "category":
            return self.move(args["id"], category=args["category"])
        if op == "delete":
            return self.delete(args["id"])
        if op == "restore":
            self.restore(args["id"])
            return {"op": "delete", "id": args["id"]}
        raise FilesError(f"Unknown change {op!r}.")


__all__ = ["CATEGORIES", "KINDS", "FilesError", "FilesIndex", "FilesService", "Item", "parse_id"]
