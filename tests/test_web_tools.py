import pytest

from personal_claude_assistant.config import WebConfig
from personal_claude_assistant.tools import web


def test_format_results():
    out = web.format_results([{"title": "T", "url": "http://x", "snippet": "s" * 300}])
    lines = out.split("\n")
    assert lines[0] == "1. T" and lines[1] == "   http://x" and len(lines[2].strip()) == 200
    assert web.format_results([]) == "No results."


def test_paginate():
    assert web.paginate("abc", 0, 10) == "abc"
    out = web.paginate("a" * 100, 0, 40)
    assert "[truncated: 100 chars total; call fetch with offset=40]" in out
    assert web.paginate("a" * 100, 80, 40) == "a" * 20


def test_extract_text():
    html = (
        "<html><body><script>x=1</script><article><h1>Title</h1><p>Hello world.</p></article></body></html>"
    )
    out = web.extract_text(html, "text/html")
    assert "Hello world" in out and "x=1" not in out
    assert web.extract_text('{"a": 1}', "application/json") == '{"a": 1}'


@pytest.mark.parametrize("host", ["127.0.0.1", "10.0.0.1", "169.254.1.1", "::1"])
def test_private_refused(host):
    assert web.is_public_address(host) is False


def test_public_literal():
    assert web.is_public_address("93.184.216.34") is True


@pytest.mark.parametrize("url", ["file:///etc/passwd", "http://127.0.0.1:8000"])
async def test_fetch_refuses(url):
    out = await web.run_fetch(WebConfig(), url)
    assert out.startswith("Fetch error")


async def test_search_dispatch(monkeypatch):
    calls = []

    def fake(q, n):
        calls.append((q, n))
        return [{"title": "A", "url": "u", "snippet": "s"}]

    monkeypatch.setattr(web, "_search_ddgs", fake)
    out = await web.run_search(WebConfig(), "hi", 99)
    assert calls == [("hi", 10)] and out.startswith("1. A")


async def test_search_error_not_raised(monkeypatch):
    def boom(q, n):
        raise RuntimeError("x")

    monkeypatch.setattr(web, "_search_ddgs", boom)
    assert (await web.run_search(WebConfig(), "hi")).startswith("Search error")
