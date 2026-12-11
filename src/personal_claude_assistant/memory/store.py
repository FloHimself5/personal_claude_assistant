"""Local fact store: every memory file of the workspace, split into short facts, in SQLite.

Full-text search via FTS5 when the local sqlite3 build has it, else a LIKE scan ranked in Python. Indexing is
incremental (file mtime, then content hash). Nothing leaves the machine: only the snippets `recall` returns go
to the model."""

from __future__ import annotations

import hashlib
import logging
import re
import sqlite3
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from . import topics

log = logging.getLogger(__name__)

TIERS = ("profile", "project", "episodic", "archive")
SOURCES = ("remember", "note", "summary", "archive", "upkeep")
SNIPPET = 220
DB_NAME = "facts.db"

_NOTE = re.compile(r"^(\d{4}-\d{2}-\d{2})\.md$")
_DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_TIME = re.compile(r"^\d{1,2}:\d{2}\s+")
_SUMMARY = re.compile(r"^#{2,}\s+conversation summary", re.I)
_WORD = re.compile(r"\w+", re.UNICODE)
STOPWORDS = frozenset(
    "a an and are as at be by did do does for from had has have how i in is it its me my of on or our "
    "the their them they this to was we were what when where which who whom why will with you your user "
    "users user's s der die das den dem des ein eine einen und oder ist sind war was wer wie wo wann warum "
    "ich du er sie es wir ihr mein meine dein von zu mit für auf im in am an hat haben".split()
)


@dataclass(frozen=True)
class Fact:
    text: str
    source: str
    date: str
    tier: str
    confidence: float = 0.7
    tags: str = ""


def default_db(ws: Path) -> Path:
    return ws / "memory" / DB_NAME


def has_fts5() -> bool:
    try:
        con = sqlite3.connect(":memory:")
        con.execute("CREATE VIRTUAL TABLE t USING fts5(x)")
        con.close()
        return True
    except sqlite3.OperationalError:
        return False


# --- parsing ------------------------------------------------------------------------------------------


def _file_kind(rel: str) -> tuple[str, str, float] | None:
    """(source, tier, confidence) for a workspace-relative memory file; None = not indexed."""
    parts = rel.split("/")
    name = parts[-1]
    if rel == topics.MEMORY_FILE:
        return ("upkeep", "profile", 0.9)
    if len(parts) == 2 and parts[0] == "memory":
        if _NOTE.match(name):
            return ("note", "episodic", 0.7)
        stem = name.removesuffix(".md")
        if stem == "open":
            return ("upkeep", "project", 0.8)
        if stem == "projects":
            return ("upkeep", "project", 0.9)
        if stem in (topics.PROFILE, *topics.TOPICS):
            return ("upkeep", "profile", 0.9)
        if stem == topics.PENDING:
            return ("remember", "profile", 0.9)
        return None
    if len(parts) == 3 and parts[:2] == ["memory", "archive"] and _NOTE.match(name):
        return ("archive", "archive", 0.5)
    return None


def parse_file(rel: str, text: str, mtime_day: str) -> list[Fact]:
    """Split one memory file into facts: one per bullet or paragraph line, headings become tags."""
    kind = _file_kind(rel)
    if kind is None:
        return []
    source, tier, conf = kind
    m = _NOTE.match(rel.rsplit("/", 1)[-1])
    day = m.group(1) if m else mtime_day
    tag = rel.rsplit("/", 1)[-1].removesuffix(".md") if not m else ""
    heading, in_summary = "", False
    out: list[Fact] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("<!--"):
            continue
        if line.startswith("#"):
            heading = line.lstrip("#").strip()
            in_summary = bool(_SUMMARY.match(line))
            continue
        body = line[2:].strip() if line[:2] in ("- ", "* ") else line
        body = _TIME.sub("", body)
        if len(body) < 3:
            continue
        src = "summary" if in_summary and source == "note" else source
        conf_ = 0.6 if src == "summary" else conf
        tags = " ".join(t for t in (tag, "" if in_summary or _DAY.match(heading) else heading) if t)
        out.append(Fact(body, src, day, tier, conf_, tags.lower()))
    return out


def memory_files(ws: Path) -> list[Path]:
    """All indexable files (MEMORY.md only while it is hand-kept, not the generated index)."""
    mem = ws / "memory"
    files = sorted(mem.glob("*.md")) if mem.is_dir() else []
    arch = mem / "archive"
    files += sorted(arch.glob("????-??-??.md")) if arch.is_dir() else []
    mf = ws / topics.MEMORY_FILE
    if mf.is_file() and not topics.is_generated(mf.read_text(encoding="utf-8")):
        files.append(mf)
    return [f for f in files if _file_kind(f.relative_to(ws).as_posix()) is not None]


def query_terms(query: str) -> list[str]:
    """Lowercase keywords without stopwords; long words are cut to a stem for prefix matching."""
    out: list[str] = []
    for w in _WORD.findall(query.lower()):
        if w in STOPWORDS or len(w) < 2:
            continue
        stem = w[: max(5, len(w) - 2)] if len(w) > 6 else w
        if stem not in out:
            out.append(stem)
    return out


# --- store --------------------------------------------------------------------------------------------


class FactStore:
    """Facts plus the per-file index state. `path=None` keeps everything in memory (eval, tests)."""

    def __init__(self, path: Path | None, *, fts: bool | None = None) -> None:
        if path is not None:
            path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(str(path) if path else ":memory:", timeout=10, check_same_thread=False)
        self.fts = has_fts5() if fts is None else fts
        self._db.executescript(
            """
            CREATE TABLE IF NOT EXISTS facts (
                id INTEGER PRIMARY KEY, text TEXT NOT NULL, source TEXT NOT NULL, date TEXT NOT NULL,
                tier TEXT NOT NULL, confidence REAL NOT NULL DEFAULT 0.7, tags TEXT NOT NULL DEFAULT '',
                origin TEXT
            );
            CREATE INDEX IF NOT EXISTS facts_origin ON facts(origin);
            CREATE TABLE IF NOT EXISTS files (path TEXT PRIMARY KEY, mtime_ns INTEGER, hash TEXT);
            """
        )
        if self.fts:
            self._db.execute(
                "CREATE VIRTUAL TABLE IF NOT EXISTS facts_fts USING "
                "fts5(text, tags, tokenize='unicode61 remove_diacritics 2')"
            )
        self._db.commit()

    def close(self) -> None:
        self._db.close()

    # writes

    def _insert(self, f: Fact, origin: str | None) -> None:
        cur = self._db.execute(
            "INSERT INTO facts(text, source, date, tier, confidence, tags, origin) VALUES (?,?,?,?,?,?,?)",
            (f.text, f.source, f.date, f.tier, f.confidence, f.tags, origin),
        )
        if self.fts:
            self._db.execute(
                "INSERT INTO facts_fts(rowid, text, tags) VALUES (?,?,?)", (cur.lastrowid, f.text, f.tags)
            )

    def _drop_origin(self, origin: str) -> None:
        if self.fts:
            self._db.execute(
                "DELETE FROM facts_fts WHERE rowid IN (SELECT id FROM facts WHERE origin = ?)", (origin,)
            )
        self._db.execute("DELETE FROM facts WHERE origin = ?", (origin,))

    def add(self, fact: Fact) -> None:
        """A fact not tied to a file (e.g. from `remember`); survives reindexing."""
        self._insert(fact, None)
        self._db.commit()

    def sync(self, ws: Path) -> int:
        """Incrementally (re)index the workspace's memory files. Returns how many files changed."""
        seen: set[str] = set()
        changed = 0
        known = {p: (m, h) for p, m, h in self._db.execute("SELECT path, mtime_ns, hash FROM files")}
        for f in memory_files(ws):
            rel = f.relative_to(ws).as_posix()
            seen.add(rel)
            try:
                st = f.stat()
            except OSError:
                continue
            old = known.get(rel)
            if old and old[0] == st.st_mtime_ns:
                continue
            raw = f.read_bytes()
            digest = hashlib.sha256(raw).hexdigest()
            if old and old[1] == digest:
                self._db.execute("UPDATE files SET mtime_ns = ? WHERE path = ?", (st.st_mtime_ns, rel))
                continue
            self._drop_origin(rel)
            day = date.fromtimestamp(st.st_mtime).isoformat()
            for fact in parse_file(rel, raw.decode("utf-8", "replace"), day):
                self._insert(fact, rel)
            self._db.execute(
                "INSERT OR REPLACE INTO files(path, mtime_ns, hash) VALUES (?,?,?)",
                (rel, st.st_mtime_ns, digest),
            )
            changed += 1
        for gone in set(known) - seen:
            self._drop_origin(gone)
            self._db.execute("DELETE FROM files WHERE path = ?", (gone,))
            changed += 1
        self._db.commit()
        if changed:
            log.debug("fact store: %d files reindexed", changed)
        return changed

    def forget(self, key: str) -> int:
        """Drop every fact whose `topics.norm` is `key` (file-backed or not). Returns how many."""
        ids = [i for i, t in self._db.execute("SELECT id, text FROM facts") if topics.norm(t) == key]
        for i in ids:
            if self.fts:
                self._db.execute("DELETE FROM facts_fts WHERE rowid = ?", (i,))
            self._db.execute("DELETE FROM facts WHERE id = ?", (i,))
        self._db.commit()
        return len(ids)

    # reads

    def long_term(self) -> list[Fact]:
        """The lasting facts (profile, topic files, `remember` ones), one per text; not daily notes."""
        rows = self._db.execute(
            "SELECT text, source, date, tier, confidence, tags FROM facts"
            " WHERE tier IN ('profile', 'project')"
            " AND (origin IS NULL OR origin IN (SELECT path FROM files WHERE path LIKE 'memory/%.md'))"
            " AND COALESCE(origin, '') NOT IN ('memory/open.md', 'MEMORY.md') AND source <> 'note'"
            " ORDER BY id"
        ).fetchall()
        seen: set[str] = set()
        out: list[Fact] = []
        for r in rows:
            if (k := topics.norm(r[0])) not in seen:
                seen.add(k)
                out.append(Fact(*r))
        return out

    def count(self) -> int:
        return int(self._db.execute("SELECT COUNT(*) FROM facts").fetchone()[0])

    def search(self, query: str, limit: int = 8, tier: str | None = None) -> list[Fact]:
        """Best matches first, duplicates (same text) folded."""
        terms = query_terms(query)
        if not terms:
            return []
        rows = self._fts(terms, tier, limit * 4) if self.fts else self._like(terms, tier, limit * 4)
        out: list[Fact] = []
        seen: set[str] = set()
        for text, source, day, tr, conf, tags in rows:
            key = topics.norm(text)
            if key in seen:
                continue
            seen.add(key)
            out.append(Fact(text, source, day, tr, conf, tags))
            if len(out) >= limit:
                break
        return out

    def _fts(self, terms: list[str], tier: str | None, n: int) -> list[tuple]:
        match = " OR ".join(f'"{t}"*' for t in terms)
        sql = (
            "SELECT f.text, f.source, f.date, f.tier, f.confidence, f.tags FROM facts_fts "
            "JOIN facts f ON f.id = facts_fts.rowid WHERE facts_fts MATCH ?"
            + (" AND f.tier = ?" if tier else "")
            + " ORDER BY bm25(facts_fts) - f.confidence, f.date DESC LIMIT ?"
        )
        args: list = [match, *([tier] if tier else []), n]
        try:
            return self._db.execute(sql, args).fetchall()
        except sqlite3.OperationalError:
            log.warning("fts query failed; falling back to LIKE")
            return self._like(terms, tier, n)

    def _like(self, terms: list[str], tier: str | None, n: int) -> list[tuple]:
        where = " OR ".join("lower(text || ' ' || tags) LIKE ?" for _ in terms)
        sql = f"SELECT text, source, date, tier, confidence, tags FROM facts WHERE ({where})" + (
            " AND tier = ?" if tier else ""
        )
        rows = self._db.execute(sql, [*(f"%{t}%" for t in terms), *([tier] if tier else [])]).fetchall()

        def score(r: tuple) -> tuple:
            hay = f"{r[0]} {r[5]}".lower()
            return (-sum(t in hay for t in terms), -r[4], r[2])

        return sorted(rows, key=score)[:n]


def format_hits(facts: list[Fact]) -> str:
    if not facts:
        return "No matching memories."
    return "\n".join(
        f"- [{f.date} · {f.source}] {f.text[:SNIPPET] + ('…' if len(f.text) > SNIPPET else '')}"
        for f in facts
    )
