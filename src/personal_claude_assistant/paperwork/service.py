"""Scan -> draft (one model call, text layer read locally) -> confirm -> filed letter + deadline reminders."""

from __future__ import annotations

import asyncio
import logging
import secrets
import shutil
from collections.abc import Awaitable, Callable
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from .schema import (
    EXTRACT_PROMPT,
    FOLDER,
    LEADS,
    TYPES,
    fields_from_json,
    filing_relpath,
    iso_day,
    material_block,
    parse_extraction,
    redact_ids,
    title_of,
)
from .store import Draft, Letter, PaperworkStore

log = logging.getLogger(__name__)

Extractor = Callable[[str, list[dict[str, Any]]], Awaitable[str]]
"""(prompt, image blocks) -> the model's answer text."""
Post = Callable[[str, int, str], Awaitable[None]]
"""(text, days before the deadline, title): post one reminder."""

IMAGE_EXT = {".jpg", ".jpeg", ".png", ".webp"}
MAX_PAGES = 6
"""Page images sent to the model (a letter rarely needs more)."""
MAX_TEXT = 20_000
MAX_DRAFTS = 20
MONTHS = (
    "january february march april may june july august september october november december".split(),
    "januar februar märz april mai juni juli august september oktober november dezember".split(),
)


def _ext(name: str) -> str:
    return Path(name).suffix.lower()


def images_to_pdf(images: list[Path], dest: Path) -> None:
    """Page images -> one PDF (Pillow; no extra dependency)."""
    from PIL import Image, ImageOps

    pages = []
    for p in images:
        with Image.open(p) as im:
            im.load()
            pages.append((ImageOps.exif_transpose(im) or im).convert("RGB"))
    if not pages:
        raise ValueError("no pages")
    pages[0].save(dest, "PDF", save_all=True, append_images=pages[1:], resolution=150.0)


class PaperworkService:
    def __init__(
        self,
        store: PaperworkStore,
        pending_dir: Path,
        library: Any = None,
        library_root: Path | None = None,
        extract: Extractor | None = None,
        post: Post | None = None,
        clock: Callable[[], datetime] = datetime.now,
        hour: int = 9,
        leads: tuple[int, ...] = LEADS,
    ) -> None:
        self.store, self.pending_dir, self.library = store, pending_dir, library
        self.library_root = library_root or (Path(library.root) if library is not None else None)
        self.extract, self.post, self.clock, self.hour, self.leads = extract, post, clock, hour, leads
        self.last_filed: dict[str, int] = {}
        """draft id -> letter id of a scan that filed itself (A10); read once by the scan endpoint."""

    def today(self) -> date:
        return self.clock().date()

    # -- intake ---------------------------------------------------------------------------------
    async def scan_bytes(self, files: list[tuple[str, bytes]], origin: str = "app") -> Draft:
        """Uploaded files (one PDF and/or page images) -> a draft to confirm."""
        if not files:
            raise ValueError("send a PDF or page images")
        did, folder = self._new_folder()
        try:
            paths = []
            for n, (name, data) in enumerate(files):
                ext = _ext(name)
                if ext not in IMAGE_EXT and ext != ".pdf":
                    raise ValueError(f"{ext or name}: send a PDF or JPEG/PNG pages")
                p = folder / f"{n:02d}{ext}"
                p.write_bytes(data)
                paths.append(p)
            return await self._draft(did, paths, origin)
        except BaseException:
            shutil.rmtree(folder, ignore_errors=True)
            raise

    async def scan_paths(self, paths: list[Path], origin: str = "chat") -> Draft:
        """Files already on disk (a chat attachment in the inbox) -> a draft; the originals stay."""
        did, folder = self._new_folder()
        try:
            copies = []
            for n, src in enumerate(paths):
                ext = _ext(src.name)
                if ext not in IMAGE_EXT and ext != ".pdf":
                    raise ValueError(f"{src.name}: not a PDF or image")
                dst = folder / f"{n:02d}{ext}"
                shutil.copyfile(src, dst)
                copies.append(dst)
            return await self._draft(did, copies, origin)
        except BaseException:
            shutil.rmtree(folder, ignore_errors=True)
            raise

    def draft_local(self, files: list[tuple[str, bytes]], fields: Any, origin: str = "mail") -> Draft:
        """A draft from fields read locally (an invoice mail's PDF): no model call; confirmed as usual."""
        did, folder = self._new_folder()
        try:
            paths = []
            for n, (name, data) in enumerate(files):
                if _ext(name) != ".pdf":
                    raise ValueError(f"{name}: not a PDF")
                p = folder / f"{n:02d}.pdf"
                p.write_bytes(data)
                paths.append(str(p))
            d = Draft(did, self.clock().isoformat(timespec="seconds"), fields, paths, origin)
            self.store.put_draft(d)
        except BaseException:
            shutil.rmtree(folder, ignore_errors=True)
            raise
        self._trim_drafts()
        log.info("paperwork: local draft %s (%s)", did, fields.type)
        return d

    def _new_folder(self) -> tuple[str, Path]:
        did = "p" + secrets.token_hex(5)
        folder = self.pending_dir / did
        folder.mkdir(parents=True, exist_ok=True)
        return did, folder

    async def material(self, paths: list[Path]) -> tuple[str, list[dict[str, Any]]]:
        """(text, image blocks): a PDF's text layer is read locally; scans and photos become page images."""
        from ..media.documents import image_block, pdf_scan_images, pdf_text

        texts: list[str] = []
        blocks: list[dict[str, Any]] = []
        for p in paths:
            if len(blocks) >= MAX_PAGES:
                break
            if p.suffix.lower() == ".pdf":
                text = await asyncio.to_thread(pdf_text, p, MAX_TEXT)
                if text.strip():
                    texts.append(text)
                else:
                    blocks += await asyncio.to_thread(pdf_scan_images, p, MAX_PAGES - len(blocks))
            else:
                blocks.append(await asyncio.to_thread(image_block, p))
        if not texts and not blocks:
            raise ValueError("could not read the scan (no text and no page images)")
        return "\n\n".join(texts) or "(the letter is in the attached page images)", blocks[:MAX_PAGES]

    async def _draft(self, did: str, paths: list[Path], origin: str) -> Draft:
        if self.extract is None:
            raise ValueError("reading letters needs the model, which is not available here")
        text, blocks = await self.material(paths)
        answer = await self.extract(f"{EXTRACT_PROMPT}\n\n{material_block(text)}", blocks)
        fields = parse_extraction(answer or "")
        d = Draft(did, self.clock().isoformat(timespec="seconds"), fields, [str(p) for p in paths], origin)
        self.store.put_draft(d)
        self._trim_drafts()
        log.info("paperwork: draft %s (%s from %s)", did, fields.type, redact_ids(fields.sender))
        return d

    def _trim_drafts(self) -> None:
        for d in self.store.drafts()[MAX_DRAFTS:]:
            self.discard(d.id)

    # -- review ---------------------------------------------------------------------------------
    def draft(self, did: str) -> Draft:
        d = self.store.draft(did)
        if d is None:
            raise LookupError("that letter draft is gone (saved or discarded already)")
        return d

    def update(self, did: str, data: dict[str, Any]) -> Draft:
        """Edits from the app: any of the field keys; the rest is kept."""
        d = self.draft(did)
        d.fields = fields_from_json({**d.fields.json(), **data})
        self.store.put_draft(d)
        return d

    def discard(self, did: str) -> None:
        d = self.draft(did)
        self.store.drop_draft(did)
        shutil.rmtree(self.pending_dir / d.id, ignore_errors=True)

    def _unique(self, dest: Path) -> Path:
        n, out = 2, dest
        while out.exists():
            out = dest.with_name(f"{dest.stem} ({n}){dest.suffix}")
            n += 1
        return out

    def commit(self, did: str, data: dict[str, Any] | None = None) -> Letter:
        """File the letter (PDF) into the library, record its deadlines, drop the draft."""
        d = self.update(did, data) if data else self.draft(did)
        if self.library_root is None:
            raise ValueError("the library is off; letters cannot be filed")
        rel = filing_relpath(d.fields, self.today())
        dest = self._unique(self.library_root / rel)
        dest.parent.mkdir(parents=True, exist_ok=True)
        files = [Path(f) for f in d.files if Path(f).exists()]
        pdfs = [f for f in files if f.suffix.lower() == ".pdf"]
        if pdfs:
            shutil.copyfile(pdfs[0], dest)
        else:
            images_to_pdf([f for f in files if f.suffix.lower() in IMAGE_EXT], dest)
        library_id = None
        relpath = dest.relative_to(self.library_root).as_posix()
        if self.library is not None:
            f = d.fields
            entry, created = self.library.save_path(
                dest, title_of(f), category="paperwork", tags=[f.type, f.sender], summary=f.summary
            )
            library_id = entry.id
            if not created:  # same content filed before: keep the old copy
                dest.unlink(missing_ok=True)
                relpath = entry.path
        letter = self.store.add_letter(d.fields, relpath, library_id, self.clock())
        self.store.drop_draft(did)
        shutil.rmtree(self.pending_dir / d.id, ignore_errors=True)
        log.info("paperwork: filed letter %d (%s)", letter.id, d.fields.type)
        return letter

    def save_text_draft(self, name: str, text: str, title: str = "") -> dict[str, Any]:
        """A letter we wrote ourselves (a cancellation draft) as a text file in the library's
        paperwork folder.
        Nothing is sent; returns {"entry": library id, "path"}. `drop_text_draft` takes it back (trash)."""
        if self.library is None:
            raise ValueError("the library is off; drafts cannot be stored")
        entry, _ = self.library.write_text(
            FOLDER, name, text, mode="overwrite", title=title or name, tags=["draft"]
        )
        return {"entry": entry.id, "path": entry.path}

    def drop_text_draft(self, entry_id: int) -> None:
        if self.library is None:
            return
        try:
            self.library.delete(int(entry_id))
        except ValueError:  # already gone
            pass

    def unfile(self, letter_id: int) -> Draft:
        """Take a filed letter back into the confirm queue: its PDF becomes a pending draft again, the letter,
        its deadlines and the library copy are dropped (the library copy goes to the trash)."""
        letter = self.store.letter(letter_id)
        if letter is None or self.library_root is None:
            raise LookupError("that letter is gone")
        src = self.library_root / letter.path
        did, folder = self._new_folder()
        files: list[str] = []
        if src.exists():
            dst = folder / "00.pdf"
            shutil.copyfile(src, dst)
            files.append(str(dst))
        d = Draft(did, self.clock().isoformat(timespec="seconds"), letter.fields, files, "auto")
        self.store.put_draft(d)
        self.store.drop_letter(letter_id)
        if self.library is not None and letter.library_id is not None:
            try:
                self.library.delete(letter.library_id)
            except ValueError:
                pass
        return d

    def mark_done(self, letter_id: int) -> bool:
        return self.store.set_action_done(letter_id)

    # -- reads ----------------------------------------------------------------------------------
    def deadlines(self, start: date, end: date, today: date | None = None) -> list[dict[str, Any]]:
        today = today or self.today()
        out = []
        for did, lid, dl in self.store.deadlines(start.isoformat(), end.isoformat()):
            letter = self.store.letter(lid)
            if letter is None:
                continue
            due = iso_day(dl.date)
            out.append(
                {
                    "id": did,
                    "date": dl.date,
                    "what": dl.what,
                    "days_left": (due - today).days if due else None,
                    "letter": letter.json(),
                }
            )
        return out

    def deadlines_text(self, month: str | None = None, days: int | None = None) -> str:
        today = self.today()
        if days:
            start, end, label = today, today + timedelta(days=max(1, min(days, 366))), f"the next {days} days"
        else:
            y, m = (int(x) for x in (month or today.strftime("%Y-%m")).split("-")[:2])
            start = date(y, m, 1)
            end = (start.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
            label = start.strftime("%B %Y")
        items = self.deadlines(start, end)
        if not items:
            return f"No open letter deadlines in {label}."
        lines = [f"Letter deadlines in {label}:"]
        for it in items:
            f, left = it["letter"]["fields"], it["days_left"]
            when = "overdue" if left is not None and left < 0 else "today" if left == 0 else f"in {left} d"
            amount = f", {f['amount']:.2f} {f['currency']}" if f.get("amount") is not None else ""
            who = f"{f['sender']} ({f['type']}{amount}) #{it['letter']['id']}"
            lines.append(f"- {it['date']} ({when}): {it['what']} - {who}")
        return "\n".join(lines)

    def find(
        self, query: str = "", type: str | None = None, month: int | None = None, year: int | None = None
    ) -> list[Letter]:
        """Words must all match sender, summary, references or type; optional type, month (1-12), year."""
        words = [w.lower() for w in query.split() if w.strip()]
        type = type.strip().lower() if type else None
        months = {name: i + 1 for names in MONTHS for i, name in enumerate(names)}
        for w in list(words):
            if month is None and w in months:
                month = months[w]
                words.remove(w)
            elif type is None and w in TYPES:
                type = w
                words.remove(w)
            elif year is None and w.isdigit() and len(w) == 4:
                year = int(w)
                words.remove(w)
        out = []
        for letter in self.store.letters():
            f = letter.fields
            if type and f.type != type:
                continue
            day = iso_day(f.date) or iso_day(letter.created)
            if month and (day is None or day.month != month):
                continue
            if year and (day is None or day.year != year):
                continue
            hay = " ".join(
                [f.sender, f.summary, f.type, *f.references, *(d.what for d in f.deadlines)]
            ).lower()
            if all(w in hay for w in words):
                out.append(letter)
        return out[:20]

    def find_text(
        self, query: str = "", type: str | None = None, month: int | None = None, year: int | None = None
    ) -> str:
        hits = self.find(query, type, month, year)
        if not hits:
            return "No filed letter matches."
        lines = []
        for letter in hits:
            f = letter.fields
            dls = "; ".join(f"{d.date} {d.what}" for d in f.deadlines)
            refs = f" [refs: {', '.join(f.references)}]" if f.references else ""
            lines.append(
                f"{letter.line()} - {f.summary}{refs}"
                + (f" [deadlines: {dls}]" if dls else "")
                + f" (library: {letter.path})"
            )
        return "\n".join(lines)

    # -- reminders ------------------------------------------------------------------------------
    def due_reminders(self, today: date) -> list[tuple[str, int, int, dict[str, Any]]]:
        """(sent key, deadline id, lead, item) for every reminder that is due today and not sent yet:
        the smallest lead that has been reached (late filing skips straight to the day-before one)."""
        out = []
        for it in self.deadlines(today, today + timedelta(days=max(self.leads)), today):
            left = it["days_left"]
            reached = [n for n in self.leads if left is not None and left <= n]
            if not reached:
                continue
            lead = min(reached)
            key = f"{it['id']}|{lead}"
            if not self.store.was_sent(key):
                out.append((key, it["id"], lead, it))
        return out

    @staticmethod
    def reminder_text(it: dict[str, Any]) -> str:
        f, left = it["letter"]["fields"], it["days_left"]
        due = iso_day(it["date"])
        when = "today" if left == 0 else "tomorrow" if left == 1 else f"in {left} days"
        day = f" ({due:%a %d %b})" if due else ""
        amount = f" {f['amount']:.2f} {f['currency']}" if f.get("amount") is not None else ""
        return (
            f"Letter deadline {when}{day}: {it['what']}{amount} - {f['sender'] or 'Unknown'} ({f['type']})."
        )

    async def check(self, now: datetime | None = None) -> int:
        now = now or self.clock()
        if self.post is None or now.hour < self.hour:
            return 0
        sent = 0
        for key, _, lead, it in self.due_reminders(now.date()):
            await self.post(self.reminder_text(it), lead, "Letter deadline")
            self.store.mark_sent(key, now)  # after the post: one that failed is tried again
            sent += 1
        return sent

    async def run(self, stop: asyncio.Event, every: float = 900.0) -> None:
        while not stop.is_set():
            try:
                await self.check()
            except Exception:
                log.exception("paperwork: reminder pass failed")
            try:
                await asyncio.wait_for(stop.wait(), every)
            except TimeoutError:
                pass

    # -- action inbox ---------------------------------------------------------------------------
    def inbox_items(self) -> list[dict[str, Any]]:
        items = [
            {
                "id": f"paperwork_draft:{d.id}",
                "kind": "paperwork",
                "title": f"Letter to review: {d.fields.sender or 'Unknown'}",
                "body": f"{d.fields.type}, scanned - check the fields, then Save or Discard",
                "open": "paperwork",
                "open_action": "review",
            }
            for d in self.store.drafts()
        ]
        for letter in self.store.letters():
            f = letter.fields
            if not f.action or letter.action_done:
                continue
            due = next((d.date for d in f.deadlines), "")
            verb = "Pay" if f.action == "payment" else "Reply to"
            amount = f" {f.amount:.2f} {f.currency}" if f.amount is not None and f.action == "payment" else ""
            items.append(
                {
                    "id": f"paperwork:{letter.id}",
                    "kind": "paperwork",
                    "title": f"{verb} {f.sender or 'letter'}{amount}",
                    "body": (f"by {due}: " if due else "") + (f.summary or f.type),
                    "open": "paperwork",
                    "open_action": "review",
                }
            )
        return items
