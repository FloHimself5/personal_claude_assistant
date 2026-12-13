"""Guard for the public repository: no tracked file holds a real-looking home folder, mail address or token.

Placeholders are fine (`/Users/someone`, `pat@shop.example`). A new hit is either personal data (remove it)
or a new placeholder: use a reserved domain (`.example`, `example.org`) or one of the names below."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

from personal_claude_assistant.diagnostics import redact as R

ROOT = Path(__file__).resolve().parents[1]
MAX_BYTES = 400_000

_HOME = re.compile(r"(?:\b[A-Za-z]:\\Users\\|(?<![\w.-])/(?:Users|home)/)([A-Za-z0-9._-]+)")
"""`/Users/<name>`, `/home/<name>`, `C:\\Users\\<name>`; not a URL path like `/api/v1/home/x`."""
HOME_NAMES = {"someone", "jarvis", "you", "me", "user", "username", "name", "example", "x", "y", "pi"}
HOME_NAMES |= {"runner", "shared", "public", "hue"}  # hue: the app API route `/home/hue/pair`

_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@([A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,})")
_RESERVED = re.compile(
    r"(?:^|\.)(?:example\.(?:com|org|net)|[a-z0-9-]+\.(?:example|invalid|test)|localhost)$"
)
"""RFC 2606 / 6761 names: nobody can own a mailbox there."""
DOMAINS = {"users.noreply.github.com", "group.calendar.google.com", "2x.png", "3x.png"}
"""Not mailboxes of people: the commit address GitHub hands out, calendar ids, `icon@2x.png`."""
ADDRESSES = {
    "git@github.com",  # the SSH clone URL
    "a@b.de",
    "a@b.com",
    "a@x.de",
    "noreply@dhl.de",  # a company sender the parcel rules are tested against
    # placeholder people at a webmail provider (the triage treats webmail senders as people)
    "friend@gmail.com",
    "sam@gmail.com",
    "jonas@gmail.com",
}

IBANS = {"DE89370400440532013000", "GB82WEST12345698765432"}
"""The example IBANs from the standard's documentation."""


def _tracked() -> list[Path]:
    try:
        r = subprocess.run(
            ["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, encoding="utf-8", errors="replace"
        )
    except OSError:
        pytest.skip("git not available")
    if r.returncode != 0:
        pytest.skip("not a git checkout")
    return [ROOT / f for f in r.stdout.split("\0") if f]


def findings(text: str) -> list[str]:
    """Kinds of personal data in `text` (with the offending value shortened), empty when clean."""
    out = [f"home folder of {m[1]!r}" for m in _HOME.finditer(text) if m[1].lower() not in HOME_NAMES]
    for m in _EMAIL.finditer(text):
        domain = m[1].lower()
        if not (_RESERVED.search(domain) or domain in DOMAINS or m[0].lower() in ADDRESSES):
            out.append(f"mail address at {domain}")
    out += [f"token-like text {m[0][:6]}…" for p in (R._SHAPES, R._SK) for m in p.finditer(text)]
    if "PRIVATE KEY-----\nMII" in text:
        out.append("private key block")
    out += [f"IBAN {m[0][:4]}…" for m in R._IBAN.finditer(text) if re.sub(r"\s", "", m[0]) not in IBANS]
    return out


def test_tracked_files_hold_no_personal_data():
    bad: list[str] = []
    for path in _tracked():
        try:
            if path.stat().st_size > MAX_BYTES:
                continue
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):  # deleted in the work tree, or binary
            continue
        bad += [f"{path.relative_to(ROOT)}: {f}" for f in findings(text)]
    assert not bad, "personal data in tracked files?\n" + "\n".join(sorted(set(bad)))


def test_findings_catch_real_looking_data_and_accept_placeholders():
    user, host = "erika.mustermann", "posteo" + ".de"
    assert findings(f"write to {user}@{host} please") == [f"mail address at {host}"]
    assert findings("open /Users/" + "erika/Documents/x") == ["home folder of 'erika'"]
    assert findings("C:\\Users\\" + "erika\\x") == ["home folder of 'erika'"]
    assert findings("cd /home/" + "erika") == ["home folder of 'erika'"]
    assert findings("key gh" + "p_" + "a1" * 18) == ["token-like text ghp_a1…"]
    assert findings("pay DE02 1203 " + "0000 0000 2020 51 now") == ["IBAN DE02…"]
    for ok in (
        "pat@shop.example, pat@example.org, a@sub.example.com, x@host.invalid",
        "/Users/someone/x and /home/jarvis/app and C:\\Users\\someone",
        "GET /api/v1/home/overview and https://h.example/home/abc",
        "icon@2x.png, DE89 3704 0044 0532 0130 00",
    ):
        assert findings(ok) == [], ok
