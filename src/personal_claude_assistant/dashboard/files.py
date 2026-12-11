"""Dashboard "Files" page helpers: contained library paths, inline-view types and their safety headers."""

from __future__ import annotations

from pathlib import Path

from ..library.store import TRASH, Entry, LibraryStore

IMAGE_TYPES = {
    "png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg", "gif": "image/gif", "webp": "image/webp"
}  # fmt: skip
PDF_TYPES = {"pdf": "application/pdf"}
TEXT_TYPES = frozenset({"txt", "md"})
TEXT_MAX = 2 * 1024 * 1024
"""Bytes of a txt/md file shown inline (the rest is cut; download for the whole file)."""
IMAGE_CSP = "sandbox; default-src 'none'; img-src 'self'; style-src 'unsafe-inline'"
PDF_CSP = (
    "default-src 'none'; script-src 'none'; object-src 'self'; img-src 'self'; style-src 'unsafe-inline'"
)
"""No `sandbox` for PDFs: Chrome refuses to render a sandboxed PDF; scripts are still blocked."""
VAULT_CSP = (
    "default-src 'none'; script-src 'self'; connect-src 'self'; style-src 'self' 'unsafe-inline'; "
    "img-src 'self' blob:; media-src blob:; frame-src blob:; object-src 'none'; base-uri 'none'; "
    "form-action 'none'; frame-ancestors 'self'"
)
"""/vault: only our own script (WebCrypto decryption) and same-origin fetches; plaintext as blob: URLs."""
PAGE_CSP = "default-src 'self'; script-src 'none'; object-src 'none'; frame-ancestors 'self'"


def ext(e: Entry) -> str:
    return Path(e.path).suffix.lower().lstrip(".")


def view_kind(e: Entry) -> str:
    """ "image", "pdf", "text" or "" (download only)."""
    x = ext(e)
    if x in IMAGE_TYPES:
        return "image"
    if x in PDF_TYPES:
        return "pdf"
    return "text" if x in TEXT_TYPES else ""


def inline_headers(e: Entry) -> tuple[str, dict[str, str]]:
    """(media type, headers) for serving an image/PDF inline: fixed type by extension, never sniffed."""
    x = ext(e)
    media = IMAGE_TYPES.get(x) or PDF_TYPES[x]
    csp = PDF_CSP if x in PDF_TYPES else IMAGE_CSP
    return media, {"Content-Security-Policy": csp, "X-Content-Type-Options": "nosniff"}


def contained_path(library: LibraryStore, e: Entry) -> Path | None:
    """The entry's existing regular file, symlinks resolved, inside the library root and not in the trash."""
    root = library.root.resolve()
    try:
        p = library.abspath(e).resolve(strict=True)
    except (OSError, RuntimeError):
        return None
    if not p.is_relative_to(root) or p.is_relative_to(root / TRASH) or not p.is_file():
        return None
    return p


def human_size(n: int) -> str:
    size = float(n)
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{n} B"


def read_text(p: Path) -> str:
    with p.open("rb") as fh:
        raw = fh.read(TEXT_MAX + 1)
    text = raw[:TEXT_MAX].decode("utf-8", errors="replace")
    return text + ("\n\n… (cut; download for the whole file)" if len(raw) > TEXT_MAX else "")
