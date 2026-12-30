#!/usr/bin/env python3
"""Privacy gate: scan tracked files for personal data and telemetry.

Generic checks always run; extra personal regexes come from the env var
PRIVACY_PATTERNS (newline-separated, from a CI secret, never stored in the repo).
Allow-list: .privacy-gate-allow (see docs/ci.md). Exit code 1 on any finding.
Hits of PRIVACY_PATTERNS never print the matched text (only file:line).
"""

from __future__ import annotations

import fnmatch
import os
import re
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

ALLOWFILE = ".privacy-gate-allow"
MAX_BYTES = 2_000_000
BINARY_EXT = {
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".jar", ".apk", ".ttf", ".otf",
    ".woff", ".woff2", ".pdf", ".zip", ".gz", ".keystore", ".so", ".lock",
}  # fmt: skip

Rule = tuple[str, "re.Pattern[str] | None"]

EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@([A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+)")
OK_EMAIL_DOMAINS = (
    "example.com", "example.org", "example.net", "noreply.github.com", "anthropic.com",
)  # fmt: skip
OK_EMAIL_LOCAL = ("noreply", "no-reply")
FILE_TLDS = {"png", "jpg", "svg", "webp", "xml", "kt", "py", "so", "json", "yaml", "md"}
RESERVED_TLDS = {"example", "invalid", "test", "localhost"}  # RFC 2606
IPV4 = re.compile(r"(?<![\d.])(\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3})(?![\d.])")
HOME_PATH = re.compile(r"(?:/Users|/home)/([A-Za-z0-9._-]+)/|\\+Users\\+([A-Za-z0-9._-]+)\\")
"""A home folder: macOS, Linux, and Windows (`C:\\Users\\name\\`, also with doubled backslashes)."""
OK_HOME_NAMES = {
    "user", "username", "name", "you", "me", "x", "foo", "runner", "ubuntu", "shared",
    "your_name", "yourname", "example", "alice", "bob", "someone", "jarvis", "assistant",
}  # fmt: skip
TOKENS = re.compile(
    r"\b(?:sk-[A-Za-z0-9_-]{20,}|gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,}"
    r"|xox[abprs]-[A-Za-z0-9-]{10,}|AKIA[0-9A-Z]{16}|AIza[0-9A-Za-z_-]{35}"
    r"|[0-9]{8,10}:[A-Za-z0-9_-]{35})\b|-----BEGIN [A-Z ]*PRIVATE KEY-----"
)
TELEMETRY = re.compile(
    r"(?i)\b(?:io\.sentry|sentry[_-]sdk|sentry\.io|firebase[-_.]analytics"
    r"|firebase[-_.]crashlytics|crashlytics|mixpanel|amplitude\.com|com\.amplitude"
    r"|segment\.io|com\.segment|google-analytics|googletagmanager|posthog|datadoghq"
    r"|newrelic|appcenter|bugsnag|appsflyer|plausible\.io)\b"
)
TELEMETRY_DIRS = ("src/", "android/")
IBAN = re.compile(r"(?<![A-Za-z0-9])([A-Z]{2}\d{2}(?: ?[A-Z0-9]{4}){2,7}(?: ?[A-Z0-9]{1,3})?)(?![A-Za-z0-9])")
OK_IBANS = {"DE89370400440532013000", "GB82WEST12345698765432", "AT611904300234573201"}
"""The sample numbers from the standard's documentation, as used in fixtures."""
CHAT_ID = re.compile(r"(?<![\w.])([1-9]\d{16,18})(?![\w.])")
"""A 17-19 digit number: the shape of a Discord user, channel or server id."""
CHAT_ID_EPOCH_MS = 1_420_070_400_000  # 2015-01-01, the zero of the time stamp inside such an id
_INVENTED = re.compile(r"12345|(\d)\1{4}")


@dataclass(frozen=True)
class Finding:
    path: str
    line: int
    kind: str
    detail: str

    def __str__(self) -> str:
        return f"{self.path}:{self.line}: [{self.kind}] {self.detail}"


def _is_route(m: re.Match[str]) -> bool:
    """`/home/rooms/<id>` is a route of the app API (docs/app-api.md), not somebody's home folder."""
    return m.group(0) == "/home/rooms/"


def _private_ip(ip: str) -> bool:
    parts = [int(x) for x in ip.split(".")]
    if max(parts) > 255:
        return False
    a, b = parts[0], parts[1]
    if a == 10 or (a == 192 and b == 168) or (a == 172 and 16 <= b <= 31):
        return True
    return a == 100 and 64 <= b <= 127  # CGNAT / Tailscale


def _real_chat_id(text: str, now_ms: float | None = None) -> bool:
    """A number that can be a real Discord id: the time stamp in its upper bits lies between the id
    epoch and now, and it does not look typed by hand (``12345…``, five equal digits in a row)."""
    if _INVENTED.search(text):
        return False
    made = (int(text) >> 22) + CHAT_ID_EPOCH_MS
    return made <= (time.time() * 1000 if now_ms is None else now_ms)


def _real_iban(text: str) -> bool:
    """A bank account number with a correct check sum (ISO 13616, mod 97) that is not a known sample.
    The check sum keeps ordinary ids and hex strings out: one in a hundred random strings passes."""
    iban = text.replace(" ", "")
    if not 15 <= len(iban) <= 34 or iban in OK_IBANS:
        return False
    digits = "".join(str(int(ch, 36)) for ch in iban[4:] + iban[:4])
    return int(digits) % 97 == 1


def load_allow(text: str) -> list[Rule]:
    """Lines: `glob` (skip file) or `glob::regex` (skip matching lines); # = comment."""
    rules: list[Rule] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        glob, _, rx = line.partition("::")
        rules.append((glob.strip(), re.compile(rx.strip()) if rx.strip() else None))
    return rules


def _rules_for(path: str, rules: list[Rule]) -> list[re.Pattern[str] | None]:
    """The line patterns of the rules whose glob matches this file (None = the whole file is allowed)."""
    return [rx for g, rx in rules if fnmatch.fnmatch(path, g)]


def scan_text(
    path: str,
    content: str,
    extra: list[re.Pattern[str]] | None = None,
    rules: list[Rule] | None = None,
) -> list[Finding]:
    allow = _rules_for(path, rules or [])  # matched once per file, not once per line
    if None in allow:
        return []
    extra = extra or []
    out: list[Finding] = []
    telemetry = path.startswith(TELEMETRY_DIRS)
    for no, line in enumerate(content.splitlines(), 1):
        if any(rx.search(line) for rx in allow):
            continue
        if any(rx.search(line) for rx in extra):
            out.append(Finding(path, no, "personal-pattern", "matches a PRIVACY_PATTERNS entry"))
        for m in EMAIL.finditer(line):
            dom = m.group(1).lower()
            local = m.group(0).split("@")[0].lower()
            if dom.endswith(OK_EMAIL_DOMAINS) or local in OK_EMAIL_LOCAL:
                continue
            tld = dom.rsplit(".", 1)[-1]
            if dom == "localhost" or tld in FILE_TLDS | RESERVED_TLDS or not tld.isalpha() or len(tld) < 2:
                continue
            out.append(Finding(path, no, "email", m.group(0)))
        for m in IPV4.finditer(line):
            if _private_ip(m.group(1)):
                out.append(Finding(path, no, "private-ip", m.group(1)))
        for m in HOME_PATH.finditer(line):
            name = (m.group(1) or m.group(2)).lower()
            if name not in OK_HOME_NAMES and not _is_route(m):
                out.append(Finding(path, no, "home-path", m.group(0)))
        if TOKENS.search(line):
            out.append(Finding(path, no, "token", "token-looking string"))
        if any(_real_iban(m.group(1)) for m in IBAN.finditer(line)):
            out.append(Finding(path, no, "iban", "bank account number with a valid check sum"))
        if any(_real_chat_id(m.group(1)) for m in CHAT_ID.finditer(line)):
            out.append(Finding(path, no, "chat-id", "17-19 digit number that can be a real Discord id"))
        tm = TELEMETRY.search(line) if telemetry else None
        if tm:
            out.append(Finding(path, no, "telemetry", tm.group(0)))
    return out


def tracked_files(root: Path) -> list[str]:
    res = subprocess.run(["git", "ls-files", "-z"], cwd=root, capture_output=True, check=True)
    return [p for p in res.stdout.decode().split("\0") if p]


def scan_repo(root: Path, patterns_env: str = "") -> list[Finding]:
    extra = [re.compile(r.strip()) for r in patterns_env.splitlines() if r.strip()]
    allow = root / ALLOWFILE
    rules = load_allow(allow.read_text(encoding="utf-8")) if allow.exists() else []
    findings: list[Finding] = []
    for rel in tracked_files(root):
        p = root / rel
        # the name of a file is public too (also of the images and archives whose content is skipped)
        findings += [Finding(rel, 0, f.kind, f.detail) for f in scan_text(rel, rel, extra, rules)]
        if p.suffix.lower() in BINARY_EXT or rel == ALLOWFILE or not p.is_file():
            continue
        if p.stat().st_size > MAX_BYTES:
            continue
        try:
            text = p.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        findings += scan_text(rel, text, extra, rules)
    return findings


def main() -> int:
    root = Path(__file__).resolve().parent.parent
    env = os.environ.get("PRIVACY_PATTERNS", "")
    findings = scan_repo(root, env)
    for f in findings:
        print(f)
    mode = "with PRIVACY_PATTERNS" if env.strip() else "generic checks only"
    print(f"privacy gate ({mode}): {len(findings)} finding(s)")
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main())
