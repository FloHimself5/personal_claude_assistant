# ruff: noqa: E501
"""Unsubscribe helper from the List-Unsubscribe header (RFC 2369) and List-Unsubscribe-Post (RFC 8058).

- ``one_click``: an https URL plus ``List-Unsubscribe-Post: List-Unsubscribe=One-Click``: the server POSTs
  ``List-Unsubscribe=One-Click`` to it, but only after the user confirmed;
- ``mailto``: the app opens a prepared mail (to, subject, body from the mailto URL);
- ``link``: any other http(s) URL; the app opens it in the browser."""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from urllib.parse import parse_qs, quote, urlsplit

ONE_CLICK, MAILTO, LINK = "one_click", "mailto", "link"
_ITEM = re.compile(r"<([^>]+)>")

Poster = Callable[[str], Awaitable[int]]
"""POSTs the one-click form to the URL; returns the HTTP status."""


@dataclass(frozen=True)
class Unsubscribe:
    kind: str
    url: str

    def to_dict(self) -> dict[str, str]:
        return {"kind": self.kind, "url": self.url}


def parse(list_unsubscribe: str, list_unsubscribe_post: str = "") -> Unsubscribe | None:
    """Best option of the header, None when there is none."""
    urls = [u.strip() for u in _ITEM.findall(list_unsubscribe or "")]
    https = [u for u in urls if u.lower().startswith("https://")]
    http = [u for u in urls if u.lower().startswith(("http://", "https://"))]
    mailto = [u for u in urls if u.lower().startswith("mailto:")]
    one_click = "list-unsubscribe=one-click" in (list_unsubscribe_post or "").replace(" ", "").lower()
    if https and one_click:
        return Unsubscribe(ONE_CLICK, https[0])
    if mailto:
        return Unsubscribe(MAILTO, prepared_mailto(mailto[0]))
    if http:
        return Unsubscribe(LINK, http[0])
    return None


def prepared_mailto(url: str) -> str:
    """The mailto URL with a subject ("unsubscribe") when the sender gave none."""
    parts = urlsplit(url)
    query = parse_qs(parts.query)
    if "subject" in {k.lower() for k in query}:
        return url
    sep = "&" if parts.query else "?"
    return f"{url}{sep}subject=unsubscribe"


class NotPublicAddress(ValueError):
    """The unsubscribe URL names this machine or a host in a private network."""


async def httpx_post(url: str) -> int:
    """The URL is whatever the mail's header says: a sender must not be able to make this machine post to
    itself or to a device in the home network, so only public addresses are contacted (as in tools/web)."""
    import asyncio

    import httpx

    from ..tools.web import is_public_address

    host = urlsplit(url).hostname or ""
    if not await asyncio.to_thread(is_public_address, host):
        raise NotPublicAddress(host)
    async with httpx.AsyncClient(timeout=20, follow_redirects=False) as c:
        r = await c.post(
            url,
            content="List-Unsubscribe=One-Click",
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
        return r.status_code


async def run(u: Unsubscribe, confirm: bool, post: Poster = httpx_post) -> dict[str, object]:
    """One-click needs `confirm`; mailto and link return the URL for the app to open (nothing is sent here)."""
    if u.kind != ONE_CLICK:
        return {"kind": u.kind, "url": u.url, "done": False, "open": u.url}
    if not confirm:
        return {"kind": u.kind, "url": u.url, "done": False, "needs_confirm": True}
    try:
        status = await post(u.url)
    except Exception as e:  # noqa: BLE001 - network errors: report, the user can open the link instead
        return {"kind": u.kind, "url": u.url, "done": False, "error": type(e).__name__}
    ok = 200 <= status < 300
    return {"kind": u.kind, "url": u.url, "done": ok, **({} if ok else {"error": f"HTTP {status}"})}


def mailto_url(to: str, subject: str, body: str) -> str:
    """A mailto: link that opens the mail app with the reviewed draft (the "open in mail app" send path)."""
    return f"mailto:{quote(to, safe='@')}?subject={quote(subject)}&body={quote(body)}"
