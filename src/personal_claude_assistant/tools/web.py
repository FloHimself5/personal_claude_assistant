"""In-process MCP server "web": compact search + fetch without extra model calls."""

import asyncio
import ipaddress
import os
import re
import socket
from typing import Any
from urllib.parse import urljoin, urlparse

import httpx
import trafilatura
from claude_agent_sdk import McpSdkServerConfig, create_sdk_mcp_server, tool

from ..config import WebConfig

MAX_DOWNLOAD = 3 * 1024 * 1024
MAX_REDIRECTS = 5
TIMEOUT = 15.0
USER_AGENT = "Mozilla/5.0 (compatible; PersonalAssistantBot/1.0)"
SNIPPET_MAX = 200


def _text(s: str) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": s}]}


def format_results(results: list[dict[str, Any]]) -> str:
    if not results:
        return "No results."
    out = []
    for i, r in enumerate(results, 1):
        snippet = " ".join(str(r.get("snippet", "")).split())[:SNIPPET_MAX]
        title = " ".join(str(r.get("title", "")).split())
        out.append(f"{i}. {title}\n   {r.get('url', '')}\n   {snippet}")
    return "\n".join(out)


def paginate(text: str, offset: int, limit: int) -> str:
    offset = max(0, offset)
    chunk = text[offset : offset + limit]
    nxt = offset + limit
    if nxt < len(text):
        chunk += f"\n[truncated: {len(text)} chars total; call fetch with offset={nxt}]"
    return chunk


def is_public_address(host: str) -> bool:
    try:
        infos = socket.getaddrinfo(host, None)
    except (socket.gaierror, UnicodeError):
        return False
    if not infos:
        return False
    for info in infos:
        try:
            ip = ipaddress.ip_address(str(info[4][0]).split("%")[0])
        except ValueError:
            return False
        if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
            ip = ip.ipv4_mapped
        if not ip.is_global or ip.is_multicast:
            return False
    return True


_TAG_RE = re.compile(r"<(script|style)\b.*?</\1>|<!--.*?-->", re.S | re.I)
_ANY_TAG_RE = re.compile(r"<[^>]+>")


def extract_text(html: str, content_type: str = "text/html") -> str:
    ct = content_type.lower()
    if "html" not in ct and "xml" not in ct:
        return html.strip()
    text = trafilatura.extract(html, include_comments=False, include_tables=True)
    if not text:
        import html as htmllib

        text = htmllib.unescape(_ANY_TAG_RE.sub(" ", _TAG_RE.sub(" ", html)))
        text = "\n".join(" ".join(line.split()) for line in text.splitlines())
        text = re.sub(r"\n{2,}", "\n", text)
    return text.strip()


# --- search backends -------------------------------------------------------


def _search_ddgs(query: str, n: int) -> list[dict[str, Any]]:
    from ddgs import DDGS

    rows = DDGS().text(query, max_results=n)
    return [{"title": r.get("title"), "url": r.get("href"), "snippet": r.get("body")} for r in rows]


async def _search_brave(query: str, n: int) -> list[dict[str, Any]]:
    key = os.environ.get("BRAVE_API_KEY")
    if not key:
        raise RuntimeError("BRAVE_API_KEY not set")
    async with httpx.AsyncClient(timeout=TIMEOUT) as c:
        r = await c.get(
            "https://api.search.brave.com/res/v1/web/search",
            params={"q": query, "count": n},
            headers={"X-Subscription-Token": key, "Accept": "application/json"},
        )
        r.raise_for_status()
    rows = r.json().get("web", {}).get("results", [])
    return [{"title": x.get("title"), "url": x.get("url"), "snippet": x.get("description")} for x in rows[:n]]


async def _search_searxng(base: str | None, query: str, n: int) -> list[dict[str, Any]]:
    if not base:
        raise RuntimeError("searxng_url not set")
    async with httpx.AsyncClient(timeout=TIMEOUT) as c:
        r = await c.get(base.rstrip("/") + "/search", params={"q": query, "format": "json"})
        r.raise_for_status()
    rows = r.json().get("results", [])
    return [{"title": x.get("title"), "url": x.get("url"), "snippet": x.get("content")} for x in rows[:n]]


async def run_search(cfg: WebConfig, query: str, max_results: int = 5) -> str:
    query = query.strip()
    if not query:
        return "Error: empty query."
    n = max(1, min(int(max_results), 10))
    try:
        if cfg.search_backend == "brave":
            rows = await _search_brave(query, n)
        elif cfg.search_backend == "searxng":
            rows = await _search_searxng(cfg.searxng_url, query, n)
        else:
            rows = []
            for attempt in range(2):  # ddgs is flaky: retry once on error or empty result
                try:
                    rows = await asyncio.to_thread(_search_ddgs, query, n)
                except Exception:
                    if attempt:
                        raise
                if rows:
                    break
    except Exception as e:  # never raise to the SDK
        return f"Search error: {type(e).__name__}: {str(e)[:150]}"
    return format_results(rows)


# --- fetch -----------------------------------------------------------------


async def _get_guarded(url: str) -> tuple[str, str, bytes]:
    """GET with manual redirects; each hop is SSRF-checked. Returns (final_url, ctype, body)."""
    async with httpx.AsyncClient(timeout=TIMEOUT, follow_redirects=False) as c:
        for _ in range(MAX_REDIRECTS + 1):
            parsed = urlparse(url)
            if parsed.scheme not in ("http", "https") or not parsed.hostname:
                raise ValueError("only http/https URLs are allowed")
            if not await asyncio.to_thread(is_public_address, parsed.hostname):
                raise ValueError("host is not a public address")
            async with c.stream("GET", url, headers={"User-Agent": USER_AGENT}) as r:
                if r.is_redirect and r.headers.get("location"):
                    url = urljoin(url, r.headers["location"])
                    continue
                r.raise_for_status()
                body = bytearray()
                async for part in r.aiter_bytes():
                    body += part
                    if len(body) > MAX_DOWNLOAD:
                        break
                ctype = r.headers.get("content-type", "").split(";")[0].strip().lower()
                return url, ctype, bytes(body[:MAX_DOWNLOAD])
    raise ValueError("too many redirects")


async def run_fetch(cfg: WebConfig, url: str, offset: int = 0) -> str:
    try:
        final, ctype, body = await _get_guarded(url.strip())
    except Exception as e:
        return f"Fetch error: {type(e).__name__}: {str(e)[:150]}"
    if not (ctype.startswith("text/") or "json" in ctype or "xml" in ctype or not ctype):
        return f"Unsupported content type: {ctype}"
    raw = body.decode("utf-8", errors="replace")
    text = await asyncio.to_thread(extract_text, raw, ctype or "text/html")
    if not text:
        return f"{final}\n\n(no text content)"
    return f"{final}\n\n{paginate(text, offset, cfg.fetch_max_chars)}"


def create_web_server(cfg: WebConfig) -> tuple[McpSdkServerConfig, list[str]]:
    @tool(
        "search",
        "Web search; returns title, URL, snippet.",
        {
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "max_results": {"type": "integer", "description": "Default 5, max 10."},
            },
            "required": ["query"],
        },
    )
    async def search(args: dict[str, Any]) -> dict[str, Any]:
        return _text(await run_search(cfg, str(args.get("query", "")), int(args.get("max_results") or 5)))

    @tool(
        "fetch",
        "Fetch a web page as plain text.",
        {
            "type": "object",
            "properties": {
                "url": {"type": "string"},
                "offset": {"type": "integer", "description": "Char offset for long pages."},
            },
            "required": ["url"],
        },
    )
    async def fetch(args: dict[str, Any]) -> dict[str, Any]:
        return _text(await run_fetch(cfg, str(args.get("url", "")), int(args.get("offset") or 0)))

    server = create_sdk_mcp_server(name="web", tools=[search, fetch])
    return server, ["mcp__web__search", "mcp__web__fetch"]
