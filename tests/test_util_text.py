from __future__ import annotations

from personal_claude_assistant.util.text import short


def test_short_joins_whitespace_and_cuts_with_an_ellipsis():
    assert short("  two\n lines\tof   text ", 40) == "two lines of text"
    assert short("abcdef", 6) == "abcdef"
    assert short("abcdefg", 6) == "abcde…"
    assert short("", 5) == "" and short(42, 5) == "42"


def test_modules_with_their_own_default_length_use_the_shared_helper():
    from personal_claude_assistant.app_api import today, widgets
    from personal_claude_assistant.debugger import nightly

    assert today._short(None) == "" and today._short("x " * 100) == short("x " * 100, today.TEXT)
    assert len(widgets._short("y" * 200)) == widgets.TEXT_CHARS
    assert nightly._short("a\nb") == "a b" and len(nightly._short("z" * 500)) == 110
