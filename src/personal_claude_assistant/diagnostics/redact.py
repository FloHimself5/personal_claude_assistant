"""Masks secrets and personal data in log text: tokens, passwords, API keys, URL secrets, emails, IBANs."""

from __future__ import annotations

import logging
import re
from collections.abc import Iterable
from pathlib import Path

MASK = "<redacted>"
_KEYS = (
    r"token|password|passwort|kennwort|passwd|pwd|secret|(?:api|secret|private|access|signing)[_-]?key|application-key|"
    r"authorization|passphrase|p256dh|code_verifier|apptoken|clientkey|otp|psk"
)
_PREFIX = r"(?<![A-Za-z0-9_-])(?:[A-Za-z0-9]*[_-])*"
"""A compound name counts as its last word: `DISCORD_TOKEN`, `app_password`, `refresh_token`. The
lookbehind lets a match start only where the name starts, which keeps long lines linear."""
_QUOTED = r"""(?P<q>["'])(?!<redacted>)(?:\\.|(?!(?P=q))[^\\\n])+(?P=q)?"""
"""A quoted value up to its own closing quote: the other kind of quote (`"it's"`) and a backslash-escaped
one (`"a\"b"`) belong to the value. Without a closing quote (cut-off text) the rest of the line goes."""
_ENV_KEY = re.compile(
    rf"""(?x)
    \b(?P<key>[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)*_KEY)
    (?P<sep>\s*[=:]\s*)
    (?!["']?<redacted>)
    (?: {_QUOTED} | [^\s"'&,;}}\]]+ )
    """
)
"""Upper-case `SOMETHING_KEY=value` (environment style). Lower-case `cache_key=` and the like stay."""
_AUTH = re.compile(
    r"""(?ix)
    \b(authorization["']?\s*[=:]\s*["']?)
    (?!(?:bearer|basic)\s|<redacted>)
    [A-Za-z][\w-]*[ ]+(?!<redacted>)[^\s"',;}]+
    """
)
"""`Authorization: <scheme> <credential>` for schemes other than Bearer/Basic (those: _BEARER)."""
# key=value / key: value / "key": "value". A quoted value is masked up to its closing quote (it may hold
# spaces); a bare one up to whitespace, quote, &, comma or brace. An auth scheme is left to _BEARER.
_KV = re.compile(
    rf"""(?ix)
    (?P<key>["']?{_PREFIX}(?:{_KEYS})\b["']?)
    (?P<sep>\s*[=:]\s*)
    (?:
        {_QUOTED}
      |
        (?!<redacted>|(?:bearer|basic)\s)[^\s"'&,;}}\]]+
    )
    """
)
_CAMEL = re.compile(
    rf"""(?x)
    (?P<key>["']?(?<![A-Za-z0-9_-])[a-z][A-Za-z0-9]*
        (?:Token|Password|Secret|(?:Api|Access|Private|Secret|Client|Signing)Key)\b["']?)
    (?P<sep>\s*[=:]\s*)
    (?:
        {_QUOTED}
      |
        (?!<redacted>|(?:[Bb]earer|[Bb]asic)\s)[^\s"'&,;}}\]]+
    )
    """
)
"""camelCase names as web APIs send them (`refreshToken`, `"accessToken": "…"`, `appPassword=`). Case
matters here: `maxTokens=5` and `cacheKey=` stay readable."""
_PEM = re.compile(
    r"-----BEGIN ([A-Z ]*)PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)", re.DOTALL
)
"""A PEM private key block, up to its END line (or the end of the text when it was cut off)."""
_COOKIE = re.compile(r"(?i)\b((?:set-)?cookie)\s*:\s*(?!<redacted>)[^\n]+")
"""Cookie headers hold several name=value pairs: the rest of the line goes."""
_USERINFO = re.compile(r"""(?i)(\b[a-z][a-z0-9+.-]{0,30}://[^\s/:@"'<>]+(?:@[^\s/:@"'<>]+)?:)[^\s/@"'<>]+@""")
"""scheme://user:password@host, also with an address as the user (`name@domain:password@host`)."""
_QUERY = re.compile(r"(?i)([?&](?:key|sig|signature|code|auth|sid|pin|pass)=)(?!<redacted>)[^&\s#]+")
"""Query parameters carrying a secret under a generic name (API key, signature, OAuth code, login); URLs
only."""
_BEARER = re.compile(r"(?i)\b(bearer|basic)\s+[A-Za-z0-9._~+/=-]{8,}")
_SK = re.compile(r"\bsk-[A-Za-z0-9_-]{20,}")
# Tokens recognizable by shape alone, wherever they appear: JWT, Discord bot token, GitHub, Google
# API key / OAuth access token, Slack, Tailscale.
_SHAPES = re.compile(
    r"""(?x)
    \beyJ[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{5,}
    | \b[MNO][A-Za-z0-9_-]{22,27}\.[A-Za-z0-9_-]{6}\.[A-Za-z0-9_-]{27,}
    | \bgh[pousr]_[A-Za-z0-9]{20,}
    | \bgithub_pat_[A-Za-z0-9_]{20,}
    | \bAIza[A-Za-z0-9_-]{35}
    | \bya29\.[A-Za-z0-9._-]{20,}
    | \bxox[abprs]-[A-Za-z0-9-]{10,}
    | \btskey-[A-Za-z0-9-]{16,}
    """
)
_IBAN = re.compile(r"\b[A-Z]{2}\d{2}\s?(?:[A-Z]{4}\s?)?(?:\d{4}\s?){2,6}\d{1,4}\b")
_URL = re.compile(r"\b[a-z][a-z0-9+.-]{0,30}://(?:[^\s\"'<>]|<(?:redacted|email|iban)>)+", re.IGNORECASE)
"""A URL up to whitespace, a quote or an angle bracket. The masks the earlier passes put in do not end
it: `?user=<email>&key=…` is still one URL, so the `key` after the mask is found."""
_LONG = re.compile(r"[A-Za-z0-9_+-]{32,}={0,2}")
_EMAIL = re.compile(
    r"(?<![A-Za-z0-9._%+-])[A-Za-z0-9._%+-]+(?:@|%40)[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}"
)


def _url(m: re.Match[str]) -> str:
    return _LONG.sub(MASK, _QUERY.sub(lambda q: q[1] + MASK, m[0]))


def _kv(m: re.Match[str]) -> str:
    q = m["q"] or ""
    return f"{m['key']}{m['sep']}{q}{MASK}{q}"


def _pem(m: re.Match[str]) -> str:
    # the END line is kept (or added) so that a second pass finds the same, already masked block
    return f"-----BEGIN {m[1]}PRIVATE KEY-----{MASK}-----END {m[1]}PRIVATE KEY-----"


def redact(text: str) -> str:
    """Idempotent; safe on any text (log lines, tracebacks, config dumps)."""
    if not text:
        return text
    text = _BEARER.sub(lambda m: f"{m[1]} {MASK}", text)
    text = _SK.sub(MASK, text)
    text = _SHAPES.sub(MASK, text)
    text = _IBAN.sub("<iban>", text)
    text = _COOKIE.sub(lambda m: f"{m[1]}: {MASK}", text)
    text = _USERINFO.sub(lambda m: f"{m[1]}{MASK}@", text)
    text = _AUTH.sub(lambda m: m[1] + MASK, text)
    if "PRIVATE KEY-----" in text:
        text = _PEM.sub(_pem, text)
    text = _KV.sub(_kv, text)
    text = _CAMEL.sub(_kv, text)
    text = _ENV_KEY.sub(_kv, text)
    text = _EMAIL.sub("<email>", text)
    return _URL.sub(_url, text)


_HOME_DIR = re.compile(r"(?:\b[A-Za-z]:)?[/\\]+(?:Users|home)[/\\]+[^/\\\s\"'<>:]+")
"""`/Users/<name>`, `/home/<name>`, `C:\\Users\\<name>`; also with the doubled backslashes of a Python repr
(`'C:\\\\Users\\\\<name>\\\\x'`, the form Windows paths take in error messages)."""
_COORDS = re.compile(r"-?\b\d{1,3}\.\d{4,}\s*[,;:/]\s*-?\d{1,3}\.\d{4,}\b")
_LATLON = re.compile(r"""(?i)\b((?:lat|lon|lng|latitude|longitude)["']?\s*[=:]\s*)-?\d{1,3}\.\d{3,}\b""")
"""A named coordinate (`lat=52.1234`, `"longitude": 13.9876`): the pair pattern misses these."""
_PHONE = re.compile(r"(?<![\w.+])\+\d{1,3}(?:[ /-]?\d){7,13}\b")
"""A phone number in international form (`+49 151 2345678`); national forms look like any other number."""
_MOBILE = re.compile(r"(?<![\w.+:/-])01[5-7]\d(?:[ /-]?\d){6,8}(?![\w:-]|\.\d)")
"""The one national form with a shape of its own: a German mobile number (`0151 2345678`, `0171/2345678`)."""
_MAC = re.compile(r"(?<![\w:-])[0-9A-Fa-f]{2}(?:([:-])[0-9A-Fa-f]{2})(?:\1[0-9A-Fa-f]{2}){4}(?![\w:-])")
"""A hardware address (Bluetooth speaker, phone, network card): six hex pairs joined by `:` or `-`."""


def hide_home(text: str, home: str | None = None) -> str:
    """Home folders shown as `~` (they carry the account name); `home` defaults to this user's."""
    home = str(Path.home()) if home is None else home
    if home and home not in ("/", "\\"):
        text = text.replace(home, "~")
        if "\\" in home:  # the same folder as a Python repr shows it
            text = text.replace(home.replace("\\", "\\\\"), "~")
    return _HOME_DIR.sub("~", text)


def hide_personal(text: str, home: str | None = None) -> str:
    """For text that leaves the machine (chat notes, bundles for the model): on top of `redact`, home
    folders become `~`, precise coordinates `<coords>` / `<coord>`, international and German mobile
    phone numbers `<phone>` and hardware addresses `<mac>`. Log files keep these: they stay local."""
    text = _COORDS.sub("<coords>", hide_home(redact(text or ""), home))
    text = _PHONE.sub("<phone>", _LATLON.sub(lambda m: m[1] + "<coord>", text))
    return _MAC.sub("<mac>", _MOBILE.sub("<phone>", text))


_NOT_A_NAME = {
    "main",
    "default",
    "jarvis",
    "assistant",
    "admin",
    "user",
    "test",
    "dev",
    "home",
    "work",
    "prod",
}
"""Instance names that are no person's name (a person defaults to the instance name)."""


def hide_names(text: str, names: Iterable[str]) -> str:
    """Known names of people (the owner, family, partner) shown as `<name>`, whole words only: as
    given, Capitalized and in CAPITALS anywhere; in lower case only as a path or address part
    (`/alex/`, `@alex`), so that a name like Max or Will does not blank ordinary words."""
    words = {w for n in names for w in (n.strip(), *re.split(r"[\s,;]+", n)) if len(w) >= 3}
    words = {w for w in words if w.lower() not in _NOT_A_NAME}
    if not words or not text:
        return text
    cased = {s for w in words for s in (w, w.capitalize(), w.upper())}
    alt = "|".join(re.escape(w) for w in sorted(cased, key=len, reverse=True))
    text = re.sub(rf"(?<![\w<])(?:{alt})(?!\w)", "<name>", text)
    if lower := sorted({w.lower() for w in words} - cased, key=len, reverse=True):
        text = re.sub(rf"(?<=[/\\@])(?:{'|'.join(map(re.escape, lower))})(?!\w)", "<name>", text)
    return text


class RedactFilter(logging.Filter):
    """Rewrites the record in place (message, args, traceback text) so every handler sees masked text."""

    def filter(self, record: logging.LogRecord) -> bool:
        if getattr(record, "_redacted", False):
            return True
        try:
            msg = record.getMessage()
        except Exception:
            msg = str(record.msg)
        record.msg, record.args = redact(msg), None
        if record.exc_info and record.exc_info[0] and not record.exc_text:
            record.exc_text = logging.Formatter().formatException(record.exc_info)
        if record.exc_text:
            record.exc_text = redact(record.exc_text)
        if record.stack_info:
            record.stack_info = redact(record.stack_info)
        record._redacted = True  # type: ignore[attr-defined]
        return True
