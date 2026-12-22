# ruff: noqa: E501
"""Local mail sorting from headers only: needs reply / info / bulk. No model, no body.

Order of the rules (first hit wins):
1. bulk: List-Unsubscribe, Precedence bulk/junk, newsletter-platform headers, ad words in the subject;
2. info: automatic mail (Auto-Submitted, no-reply senders, Precedence list, List-Id), receipts and notices;
3. reply: known senders (contacts, people you wrote to, config), replies to your mail, a direct question;
4. reply: a personal mail addressed to you with few recipients; else info.
"""

from __future__ import annotations

import email
import email.policy
import hashlib
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from email.header import decode_header, make_header
from email.utils import getaddresses, parseaddr, parsedate_to_datetime

REPLY, INFO, BULK = "reply", "info", "bulk"
CATEGORIES = (REPLY, INFO, BULK)

_NOREPLY = re.compile(
    r"^(no[-_.]?reply|do[-_.]?not[-_.]?reply|donotreply|noreply|mailer-daemon|postmaster|bounces?|"
    r"notifications?|notify|alerts?|newsletter|automated)([-+_.].*)?@",
    re.I,
)
_ESP = ("x-campaign", "x-campaignid", "x-mailchimp", "x-mc-user", "x-sg-eid", "x-mailgun-tag", "feedback-id",
        "x-newsletter", "x-mailer-recptid", "x-cmae-score", "x-rpcampaign", "x-ems-campaign")  # fmt: skip
_BULK_WORDS = re.compile(
    r"newsletter|% (off|rabatt)|\d+ ?%|rabatt|gutschein|angebot|sale\b|deal|aktion|nur heute|letzte chance|"
    r"last chance|exklusiv|exclusive|webinar|sparen|save \d|black friday|cyber monday|gewinnspiel",
    re.I,
)
_INFO_WORDS = re.compile(
    r"rechnung|invoice|receipt|quittung|beleg|bestellung|order|versand|shipped|zustell|lieferung|delivery|"
    r"paket|kontoauszug|statement|passwort|password|verif|code|bestätigung|confirmation|ticket|buchung|"
    r"booking|terminerinnerung|reminder|erinnerung|sicherheit|security|login|anmeldung",
    re.I,
)
_REPLY_PREFIX = re.compile(r"^\s*(re|aw|antw|sv|wg)\s*:", re.I)
_WEBMAIL = {"gmail.com", "googlemail.com", "gmx.de", "gmx.net", "web.de", "outlook.com", "hotmail.com",
            "icloud.com", "me.com", "yahoo.com", "yahoo.de", "posteo.de", "mailbox.org", "t-online.de",
            "freenet.de", "proton.me", "protonmail.com"}  # fmt: skip
MAX_PERSONAL_RECIPIENTS = 4


def _text(v: str | None) -> str:
    if not v:
        return ""
    try:
        return str(make_header(decode_header(v)))
    except Exception:  # noqa: BLE001 - broken encodings: keep the raw header
        return v


def addr_hash(address: str) -> str:
    """Known senders are stored as hashes, never as plain addresses."""
    return hashlib.sha256(address.strip().lower().encode()).hexdigest()[:32]


@dataclass
class Headers:
    sender: str = ""
    name: str = ""
    subject: str = ""
    date: str = ""  # ISO 8601, UTC
    to: list[str] = field(default_factory=list)
    cc: list[str] = field(default_factory=list)
    message_id: str = ""
    in_reply_to: str = ""
    list_unsubscribe: str = ""
    list_unsubscribe_post: str = ""
    precedence: str = ""
    auto_submitted: str = ""
    list_id: str = ""
    esp: bool = False
    """A newsletter-platform header (Mailchimp, SendGrid, Feedback-ID, ...) is present."""

    @property
    def recipients(self) -> int:
        return len(self.to) + len(self.cc)


def own_names(raw: bytes, me: set[str]) -> list[str]:
    """What the sender calls the user: the display names next to the user's own addresses in To/Cc. They are
    masked before the mail goes to the model, so the user's name is covered without any configuration."""
    msg = email.message_from_bytes(raw, policy=email.policy.compat32)
    fields = [str(v) for k in ("To", "Cc") for v in msg.get_all(k, [])]
    # split first, decode after: an encoded name may hold a comma ("Last, First")
    names = [_text(n).strip() for n, a in getaddresses(fields) if a.strip().lower() in me]
    return list(dict.fromkeys(n for n in names if n and "@" not in n))


def parse_headers(raw: bytes) -> Headers:
    msg = email.message_from_bytes(raw, policy=email.policy.compat32)
    name, sender = parseaddr(_text(msg.get("From", "")))
    date = ""
    try:
        if d := msg.get("Date"):
            dt = parsedate_to_datetime(str(d))
            dt = dt if dt.tzinfo else dt.replace(tzinfo=UTC)
            date = dt.astimezone(UTC).isoformat(timespec="seconds")
    except (TypeError, ValueError, IndexError, OverflowError):
        date = ""
    keys = {k.lower() for k in msg.keys()}
    return Headers(
        sender=sender.strip().lower(),
        name=name.strip(),
        subject=" ".join(_text(msg.get("Subject", "")).split()),
        date=date,
        to=[a.lower() for _, a in getaddresses(msg.get_all("To", [])) if a],
        cc=[a.lower() for _, a in getaddresses(msg.get_all("Cc", [])) if a],
        message_id=str(msg.get("Message-ID", "")).strip(),
        in_reply_to=str(msg.get("In-Reply-To", "")).strip(),
        list_unsubscribe=" ".join(str(msg.get("List-Unsubscribe", "")).split()),
        list_unsubscribe_post=str(msg.get("List-Unsubscribe-Post", "")).strip(),
        precedence=str(msg.get("Precedence", "")).strip().lower(),
        auto_submitted=str(msg.get("Auto-Submitted", "")).strip().lower(),
        list_id=str(msg.get("List-Id", "")).strip(),
        esp=any(k in keys for k in _ESP),
    )


@dataclass(frozen=True)
class Verdict:
    category: str
    reason: str


class Known:
    """Known senders: hashed addresses (contacts, people you wrote to) plus plain config entries
    (addresses or `@domain`)."""

    def __init__(self, hashes: Callable[[str], bool] | set[str] = frozenset(), extra: list[str] = ()) -> None:  # type: ignore[assignment]
        self._has = hashes if callable(hashes) else hashes.__contains__
        self.addresses = {e.strip().lower() for e in extra if "@" in e and not e.strip().startswith("@")}
        self.domains = {e.strip().lower().lstrip("@") for e in extra if e.strip().startswith("@")}

    def __call__(self, address: str) -> bool:
        a = address.strip().lower()
        if not a:
            return False
        return a in self.addresses or a.rpartition("@")[2] in self.domains or self._has(addr_hash(a))


def classify(
    h: Headers, me: set[str], known: Callable[[str], bool], my_ids: Callable[[str], bool] | None = None
) -> Verdict:
    """Sorts one mail from its headers. `me`: your addresses; `my_ids(message_id)`: True for mail you sent."""
    sender = h.sender
    if h.list_unsubscribe:
        return Verdict(BULK, "List-Unsubscribe")
    if h.precedence in ("bulk", "junk"):
        return Verdict(BULK, f"Precedence: {h.precedence}")
    if h.esp:
        return Verdict(BULK, "newsletter platform")
    if sender in me:
        return Verdict(INFO, "from you")
    if h.auto_submitted and h.auto_submitted != "no":
        return Verdict(INFO, "automatic")
    if _NOREPLY.match(sender):
        return Verdict(INFO, "no-reply sender")
    if h.precedence == "list" or h.list_id:
        return Verdict(INFO, "mailing list")
    is_known = known(sender)
    if _BULK_WORDS.search(h.subject) and not is_known:
        return Verdict(BULK, "ad words")
    if my_ids is not None and h.in_reply_to and my_ids(h.in_reply_to):
        return Verdict(REPLY, "reply to your mail")
    if is_known:
        return Verdict(REPLY, "known sender")
    direct = bool(me) and any(a in me for a in h.to) and h.recipients <= MAX_PERSONAL_RECIPIENTS
    if direct and (_REPLY_PREFIX.match(h.subject) or "?" in h.subject):
        return Verdict(REPLY, "question to you")
    if _INFO_WORDS.search(h.subject):
        return Verdict(INFO, "notice")
    if direct:
        if sender.rpartition("@")[2] in _WEBMAIL:
            return Verdict(REPLY, "personal mail")
        return Verdict(REPLY, "addressed to you")
    return Verdict(INFO, "other")


def when(h: Headers, now: datetime) -> str:
    return h.date or now.astimezone(UTC).isoformat(timespec="seconds")
