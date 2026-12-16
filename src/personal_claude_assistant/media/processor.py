"""Turns a message's attachments into transcript text, image blocks and document text for the agent."""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx

from ..core.interfaces import Attachment
from .documents import image_block, pdf_scan_images, pdf_text
from .inbox import TooLarge, download
from .stt_text import clean_lang
from .transcribe import Transcriber, TranscriptionError

log = logging.getLogger(__name__)

_DOC_TAG = re.compile(r"(?i)<\s*/?\s*attached_document\b[^>\n]*>?")
_NAME_UNSAFE = re.compile(r'["<>\r\n]')


def document_block(name: str, text: str) -> str:
    """A document's text for the prompt, marked untrusted. The text and the file name come from whoever
    wrote the document, so neither may close the block (or open a second one) and continue as chat text."""
    return (
        f'<attached_document name="{_NAME_UNSAFE.sub("_", name)}" trust="untrusted">\n'
        f"{_DOC_TAG.sub('', text)}\n</attached_document>"
    )


AUDIO_EXT = {".ogg", ".oga", ".opus", ".mp3", ".m4a", ".wav", ".aac", ".flac", ".webm"}
IMAGE_EXT = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".heic"}

Downloader = Callable[[Attachment, Path, int], Awaitable[Path]]


def kind(att: Attachment) -> str:
    """audio | image | pdf | other."""
    mime = (att.content_type or "").split(";")[0].strip().lower()
    ext = Path(att.filename).suffix.lower()
    if mime.startswith("audio/") or ext in AUDIO_EXT or att.duration is not None:
        return "audio"
    if mime.startswith("image/") or ext in IMAGE_EXT:
        return "image"
    if mime == "application/pdf" or ext == ".pdf":
        return "pdf"
    return "other"


@dataclass
class VoiceResult:
    transcripts: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    rest: list[Attachment] = field(default_factory=list)
    """The non-audio attachments."""


@dataclass
class FilesResult:
    text: str = ""
    """Appended to the user's message (document text, notes about skipped files)."""
    images: list[dict[str, Any]] = field(default_factory=list)
    notices: list[str] = field(default_factory=list)
    """Told to the user directly (e.g. scanned PDF without text)."""


class MediaProcessor:
    def __init__(
        self,
        inbox: Path,
        transcriber: Transcriber,
        max_mb: float = 20,
        downloader: Downloader | None = None,
    ) -> None:
        self.inbox = inbox
        self.transcriber = transcriber
        self.max_bytes = int(max_mb * 1024 * 1024)
        self._download = downloader or download

    async def _fetch(self, att: Attachment) -> str | None:
        """Download into the inbox; returns an error text or None (att.path set)."""
        if att.path:
            return None
        try:
            att.path = str(await self._download(att, self.inbox, self.max_bytes))
        except TooLarge:
            return f"{att.filename} is larger than {self.max_bytes // (1024 * 1024)} MB; skipped."
        except (httpx.HTTPError, OSError) as e:
            log.warning("download of %s failed: %s", att.filename, e)
            return f"I couldn't download {att.filename}."
        return None

    async def transcribe(self, attachments: list[Attachment]) -> VoiceResult:
        """Transcribe the audio attachments (others untouched)."""
        res = VoiceResult()
        for att in attachments:
            if kind(att) != "audio":
                res.rest.append(att)
                continue
            err = await self._fetch(att)
            if err:
                res.errors.append(err)
                continue
            assert att.path
            try:
                lang = clean_lang(att.lang)
                kw = {"language": lang} if lang else {}  # no hint: called as before (auto-detect)
                text = await self.transcriber.transcribe(Path(att.path), **kw)
            except TranscriptionError as e:
                res.errors.append(str(e))
                continue
            except Exception:
                log.exception("transcription failed for %s", att.filename)
                res.errors.append(f"Transcription of {att.filename} failed.")
                continue
            if text:
                res.transcripts.append(text)
            else:
                res.errors.append("I couldn't hear any speech in that voice memo.")
        return res

    def _where(self, path: Path, source: str | None) -> str:
        """Hint so the agent can keep the file (file_save) or hand it to a helper agent."""
        msg = f", message {source}" if source else ""
        return f"(Inbox file: data/inbox/{path.name}{msg})"

    async def files(self, attachments: list[Attachment], source: str | None = None) -> FilesResult:
        """Images -> image blocks; PDFs -> text (scans: page images); others noted by name.

        Every downloaded file also gets an inbox-path hint; `source` is the message id."""
        res = FilesResult()
        parts: list[str] = []
        for att in attachments:
            k = kind(att)
            if k == "audio":
                continue
            if k == "other":
                note = f"(The user also attached {att.filename}, a file type you can't read.)"
                if await self._fetch(att) is None and att.path:
                    note += " " + self._where(Path(att.path), source)
                parts.append(note)
                continue
            err = await self._fetch(att)
            if err:
                res.notices.append(err)
                continue
            assert att.path
            path = Path(att.path)
            hint = self._where(path, source)
            try:
                if k == "image":
                    res.images.append(await asyncio.to_thread(image_block, path))
                    parts.append(f"(Photo attached: {att.filename}) {hint}")
                else:
                    text = await asyncio.to_thread(pdf_text, path)
                    if text.strip():
                        parts.append(f"{document_block(att.filename, text)}\n{hint}")
                        continue
                    scans = await asyncio.to_thread(pdf_scan_images, path)
                    if scans:
                        res.images.extend(scans)
                        parts.append(
                            f"(Scanned PDF {att.filename}: its first {len(scans)} page(s) "
                            f"are attached as images.) {hint}"
                        )
                    else:
                        res.notices.append(
                            f"{att.filename} has no text layer; scanned PDFs aren't supported yet."
                        )
            except Exception:
                log.exception("could not read %s", att.filename)
                res.notices.append(f"I couldn't read {att.filename}.")
        res.text = "\n\n".join(parts)
        return res
