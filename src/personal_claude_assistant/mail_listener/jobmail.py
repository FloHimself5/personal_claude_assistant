"""Job mail handling inside the mail listener, all local and rule based.

* Job alerts: mail from a configured alert sender with a job-alert subject is written raw as ``.eml``
  (0600) to a drop dir for another tool to parse; it never reaches the sorting rules or the agent.
* Replies: mail from the domain of a company in the application tracker (CSV, read-only) is classified
  with keyword rules; one card asks the user whether to update the tracker. Mail text stays local until
  the user taps the button (then subject + first 500 chars go to the agent).
"""

from __future__ import annotations

import csv
import email
import hashlib
import html
import logging
import os
import re
from dataclasses import dataclass
from email import policy
from email.message import EmailMessage
from pathlib import Path
from urllib.parse import urlparse

log = logging.getLogger(__name__)

SNIPPET_CHARS = 500
KINDS = ("interview invitation", "rejection", "confirmation")

_NOT_ALERT = (
    "passwort", "password", "verify", "verifizier", "bestätige", "confirm your", "sicherheit", "security",
    "anmeld", "sign-in", "sign in", "login", "einloggen", "konto", "account", "datenschutz", "privacy",
    "rechnung", "invoice", "abo", "subscription",
)  # fmt: skip

_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (  # first hit wins: rejections beat polite openers
    (
        "rejection",
        (
            "absage",
            "leider",
            "unfortunately",
            "regret to inform",
            "not be moving forward",
            "other candidates",
            "andere bewerber",
            "andere kandidat",
            "nicht berücksichtigen",
            "not selected",
            "decided not to proceed",
        ),
    ),  # fmt: skip
    (
        "interview invitation",
        (
            "einladung",
            "interview",
            "vorstellungsgespräch",
            "kennenlerngespräch",
            "termin",
            "invite you",
            "invitation",
            "telefonat",
            "video call",
            "gespräch",
        ),
    ),  # fmt: skip
    (
        "confirmation",
        (
            "eingangsbestätigung",
            "eingegangen",
            "erhalten",
            "received your application",
            "application received",
            "thank you for applying",
            "danke für ihre bewerbung",
            "vielen dank für ihre bewerbung",
            "confirmation",
            "bestätigung",
        ),
    ),  # fmt: skip
)


def sender_domain(sender: str) -> str:
    return sender.rpartition("@")[2].strip().lower()


def is_alert(sender: str, subject: str, senders: list[str], hints: list[str]) -> bool:
    """Alert sender (``@domain`` suffix, or a full address) and a job-alert subject, no account mail."""
    s, subj = sender.lower(), subject.lower()
    dom = sender_domain(s)
    if not any(
        s == p.lower() or dom == (d := p.lower().lstrip("@")) or dom.endswith("." + d) for p in senders
    ):
        return False
    if any(w in subj for w in _NOT_ALERT):
        return False
    return any(h.lower() in subj for h in hints)


def classify(subject: str, body: str) -> str:
    """'interview invitation' | 'rejection' | 'confirmation' | '' from DE/EN keywords."""
    text = f"{subject}\n{body[:3000]}".lower()
    for kind, words in _RULES:
        if any(w in text for w in words):
            return kind
    return ""


def body_text(raw: bytes) -> str:
    """Whitespace-collapsed plain text of a raw message (HTML stripped)."""
    msg = email.message_from_bytes(raw, policy=policy.default)
    body = ""
    if isinstance(msg, EmailMessage):
        part = msg.get_body(preferencelist=("plain", "html"))
        if part is not None:
            try:
                body = part.get_content()
            except Exception:
                body = ""
            if part.get_content_type() == "text/html":
                body = html.unescape(
                    re.sub(r"<[^>]+>", " ", re.sub(r"(?is)<(script|style).*?</\1>", " ", body))
                )
    return " ".join(body.split())


def drop_name(raw: bytes, sender: str, today: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", sender.lower()).strip("-")[:40] or "unknown"
    return f"{today}_{slug}_{hashlib.sha1(raw).hexdigest()[:10]}.eml"


def write_drop(drop_dir: Path, name: str, raw: bytes) -> Path:
    """Write ``raw`` as ``drop_dir/name`` with mode 0600 (same content -> same file, so retries are safe)."""
    drop_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    path = drop_dir / name
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(raw)
    os.chmod(path, 0o600)
    return path


# --- tracker -----------------------------------------------------------------------------------------

_COMPANY_COLS = ("company", "firma", "unternehmen", "employer")
_DOMAIN_COLS = ("url", "career", "karriere", "domain", "website", "link", "web")
_SECOND_LEVEL = {"co", "com", "org", "gov", "ac"}


def registrable(host: str) -> str:
    """Rough registrable domain: last two labels (three for ``co.uk``-style)."""
    labels = [x for x in host.lower().strip(".").split(".") if x]
    if len(labels) >= 3 and labels[-2] in _SECOND_LEVEL and len(labels[-1]) == 2:
        return ".".join(labels[-3:])
    return ".".join(labels[-2:])


def _host(cell: str) -> str:
    cell = cell.strip()
    if not cell:
        return ""
    if "@" in cell and "/" not in cell:
        cell = cell.rpartition("@")[2]
    host = urlparse(cell if "//" in cell else f"//{cell}").hostname or ""
    return registrable(host) if "." in host else ""


def load_tracker_domains(path: Path, aliases: dict[str, list[str]] | None = None) -> dict[str, str]:
    """{domain: company} from the tracker CSV (company column + URL/careers/domain columns) and aliases."""
    out: dict[str, str] = {}
    try:
        with path.expanduser().open(encoding="utf-8-sig", newline="") as f:
            sample = f.read(2048)
            f.seek(0)
            try:
                dialect = csv.Sniffer().sniff(sample, delimiters=",;\t")
            except csv.Error:
                dialect = csv.excel
            rows = list(csv.DictReader(f, dialect=dialect))
    except OSError as e:
        log.warning("job replies: tracker unreadable (%s)", type(e).__name__)
        rows = []
    for row in rows:
        low = {(k or "").strip().lower(): (v or "") for k, v in row.items()}
        company = next(
            (v.strip() for k, v in low.items() if v.strip() and any(c in k for c in _COMPANY_COLS)), ""
        )
        if not company:
            continue
        for k, v in low.items():
            if any(c in k for c in _DOMAIN_COLS) and (d := _host(v)):
                out.setdefault(d, company)
    for company, domains in (aliases or {}).items():
        for d in domains:
            out[registrable(d.lower().lstrip("@"))] = company
    return out


def company_for(sender: str, domains: dict[str, str]) -> str:
    d = sender_domain(sender)
    for dom, company in domains.items():
        if d == dom or d.endswith("." + dom):
            return company
    return ""


@dataclass
class Reply:
    company: str
    kind: str
    subject: str
    snippet: str
    date: str


def reply_goal(r: Reply) -> str:
    return (
        f"The user got a {r.kind} from {r.company} on {r.date}. Follow instructions/status.md.\n"
        f"Mail subject: {r.subject}\nStart of the mail: {r.snippet}"
    )
