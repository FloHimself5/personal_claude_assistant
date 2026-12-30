"""Diagnostics: redaction, log rotation, error grouping, notifications, /errors, debug bundle (fakes only)."""

from __future__ import annotations

import asyncio
import io
import logging
from datetime import date, datetime, timedelta
from types import SimpleNamespace

import pytest

from personal_claude_assistant.config import LoggingConfig, Settings
from personal_claude_assistant.diagnostics.bundle import build_bundle, env_keys, mask_config
from personal_claude_assistant.diagnostics.commands import (
    check_errors,
    errors_command,
    format_errors,
    parse_hours,
)
from personal_claude_assistant.diagnostics.logsetup import DailyFileHandler, setup_logging
from personal_claude_assistant.diagnostics.redact import RedactFilter, redact
from personal_claude_assistant.diagnostics.tracker import (
    ErrorStore,
    ErrorTracker,
    RateLimit,
    component,
    fingerprint,
    normalize,
    note_text,
)
from personal_claude_assistant.doctor import build_checks

# --- redaction ----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "leak", "kept"),
    [
        ("Dashboard: http://127.0.0.1:8787/login?token=s3cr3tTok", "s3cr3tTok", "token=<redacted>"),
        ("Authorization: Bearer eyJhbGciOi.abc-def", "eyJhbGciOi", "Bearer <redacted>"),
        ("login password=hunter22 user=x", "hunter22", "user=x"),
        ("passwd: letmein", "letmein", "passwd: <redacted>"),
        ("Passwort: geheim1", "geheim1", "Passwort: <redacted>"),
        ("app_kennwort=geheim2 x", "geheim2", "app_kennwort=<redacted> x"),
        ('{"api_key": "AKIA123", "n": 1}', "AKIA123", '"n": 1'),
        ("client_secret=abc123&x=1", "abc123", "&x=1"),
        ("headers hue-application-key: AbCd1234", "AbCd1234", "hue-application-key"),
        ("GET https://h/x/0123456789abcdef0123456789abcdef/y", "0123456789abcdef", "https://h/x/"),
        ("GET https://h/cal/jane.doe%40gmail.com/events", "jane.doe", "<email>"),
        ("mail from jane.doe@example.org failed", "jane.doe", "from <email> failed"),
        ("calendar abc123@group.calendar.google.com", "abc123@", "<email>"),
        ("key sk-" + "ant-api03-ABCDEFGHIJKLMNOPQRSTUVWX", "ABCDEFGHIJ", "key <redacted>"),
        ('password="correct horse staple" user=x', "horse staple", 'password="<redacted>" user=x'),
        ("{'secret': 'two words', 'n': 1}", "words", "'secret': '<redacted>', 'n': 1"),
        (
            "connect imap://bob:p4ss!w@mail.example.org:993/INBOX",
            "p4ss",
            "imap://bob:<redacted>@mail.example.org",
        ),
        (
            "connect imaps://bob@mail.example.org:p4ss!w@imap.example.org:993/INBOX",
            "p4ss",
            "imaps://<email>:<redacted>@imap.example.org:993/INBOX",
        ),
        ("Authorization: abcDEF123456", "abcDEF123456", "Authorization: <redacted>"),
        ("authorization=abcDEF123456&x=1", "abcDEF123456", "&x=1"),
        ("sent Cookie: sid=abc123; theme=dark9", "dark9", "Cookie: <redacted>"),
        ("got Set-Cookie: sid=abc123; Path=/", "abc123", "Set-Cookie: <redacted>"),
        ("passphrase: opensesame ok", "opensesame", "passphrase: <redacted> ok"),
        ("GET https://api.example/route?key=AbC123&x=1", "AbC123", "?key=<redacted>&x=1"),
        ("cb http://localhost:1/cb?state=ok&code=4/0AbCdEf-g", "0AbCdEf", "&code=<redacted>"),
        # compound names: the last word decides
        ("env DISCORD_TOKEN=abc.def-123 ok", "abc.def", "DISCORD_TOKEN=<redacted> ok"),
        ("JARVIS_APP_TOKEN: qq11ww22", "qq11ww22", "JARVIS_APP_TOKEN: <redacted>"),
        ("app_password: abcd-efgh x=1", "abcd-efgh", "app_password: <redacted> x=1"),
        ("{'device_token': 'zz99yy88', 'n': 1}", "zz99yy88", "'device_token': '<redacted>', 'n': 1"),
        ("run --api-token=zz99yy88 now", "zz99yy88", "--api-token=<redacted> now"),
        ("SECRET_KEY=abc123 and secret-key: def456", "abc123", "secret-key: <redacted>"),
        ("ZEPP_PASSWORD='two words' next", "two words", "ZEPP_PASSWORD='<redacted>' next"),
        ("TOMTOM_KEY=AbCd1234 traffic=1", "AbCd1234", "TOMTOM_KEY=<redacted> traffic=1"),
        ('MAPS_KEY: "AbCd 1234", x', "AbCd", 'MAPS_KEY: "<redacted>", x'),
        ("push p256dh=BNcRdreALRFX ok", "BNcRdreALRFX", "p256dh=<redacted> ok"),
        ("pkce code_verifier=abcDEF123456&x=1", "abcDEF123456", "code_verifier=<redacted>&x=1"),
        ("Authorization: Token abcdef123456 sent", "abcdef123456", "Authorization: <redacted> sent"),
        ('{"Authorization": "ApiKey abc.def12"}', "abc.def12", '"Authorization": "<redacted>"'),
        ("login otp=987654 ok", "987654", "otp=<redacted> ok"),
        ("wifi psk: sup3rs3cret ssid=HomeNet", "sup3rs3cret", "psk: <redacted> ssid=HomeNet"),
        ("GET https://h.example/v1?auth=AbC123&x=1", "AbC123", "?auth=<redacted>&x=1"),
        ("GET https://h.example/v1?u=x&pass=hunter7&sid=zz99", "hunter7", "&pass=<redacted>&sid=<redacted>"),
        ("GET https://h.example/unlock?pin=4711", "4711", "?pin=<redacted>"),
    ],
)
def test_redact_patterns(raw, leak, kept):
    out = redact(raw)
    assert leak not in out and kept in out
    assert redact(out) == out  # idempotent


def test_redact_leaves_harmless_text():
    for s in (
        "token count 5",
        "tokens=5 in 3 turns",
        "short hash abc123 ok",
        "path /tmp/x.log",
        "exit code=2 key=home",
        "GET https://h.example/x?q=1&page=2",
        "cookies enabled: yes",
        "see https://h.example/a@b for docs",
        "clone ssh://git@buildhost:22/team/repo@v2 or http://h.example:8080/x@y",
        "input_tokens=500 output_tokens=20 max_tokens=4096",
        "token_count=5 token_file missing, password_env unset",
        "cache_key=today sort_key=name dedupe-key=7",
        "PRIMARY KEY (id), KEY_COUNT=3",
        "auth: failed, pin=17 high, pass=3 fail=0",
        "GET https://h.example/x?session=12&passes=2",
    ):
        assert redact(s) == s


# Fake tokens are assembled at run time so that no secret scanner mistakes this file for a leak.
_SHAPED = [
    "eyJ" + "a" * 12 + "." + "eyJ" + "b" * 12 + "." + "c" * 20,  # JWT
    "M" + "x" * 23 + "." + "y" * 6 + "." + "z" * 27,  # Discord bot token
    "gh" + "p_" + "a1" * 18,
    "github_" + "pat_" + "a1_" * 10,
    "AI" + "za" + "b" * 35,
    "ya" + "29." + "c" * 30,
    "xo" + "xb-" + "1234-5678-abcdefgh",
    "ts" + "key-auth-" + "kA1b2C3d4CNTRL-" + "e5" * 12,  # Tailscale
]


@pytest.mark.parametrize("token", _SHAPED)
def test_redact_tokens_known_by_shape(token):
    out = redact(f"login failed with {token} (retrying)")
    assert out == "login failed with <redacted> (retrying)" and redact(out) == out


@pytest.mark.parametrize(
    "iban", ["DE89370400440532013000", "DE89 3704 0044 0532 0130 00", "GB82 WEST 1234 5698 7654 32"]
)
def test_redact_iban(iban):
    out = redact(f"transfer to {iban} booked")
    assert out == "transfer to <iban> booked" and redact(out) == out


def test_redact_shapes_leave_harmless_text():
    for s in (
        "personal_claude_assistant.router.handle_incoming_message_for_chat failed",
        "2026-12-10 10:00:00 job 3f9a1c2b took 1234 ms",
        "order AB12 shipped, 4 items",
        "version 1.2.3 of pkg.module.name",
    ):
        assert redact(s) == s


def test_redact_stays_fast_on_long_lines():
    """The filter runs on every log record: one long blob must not cost seconds (it once was quadratic)."""
    import time

    n = 40_000
    lines = ["A1b2C3d4" * (n // 8), "abc.def." * (n // 8), "_".join(["abc"] * (n // 4)), "A_" * (n // 2)]
    lines += ["a1B2c3D4" * (n // 8), "abTokenX" * (n // 8), "aKey bSecretz " * (n // 14)]
    start = time.perf_counter()
    for line in lines:
        assert redact(line) == line
    assert time.perf_counter() - start < 2.0  # linear: ~30 ms; quadratic: over 20 s


@pytest.mark.parametrize(
    ("raw", "masked"),
    [
        ("lidl: refreshToken=abc123def", "lidl: refreshToken=<redacted>"),
        ('{"accessToken": "abc 123", "expiresIn": 3600}', '{"accessToken": "<redacted>", "expiresIn": 3600}'),
        ("idToken: abc123 appPassword=hunter2", "idToken: <redacted> appPassword=<redacted>"),
        ("clientSecret='abc' xApiKey=abc123", "clientSecret='<redacted>' xApiKey=<redacted>"),
        ("headers {'apptoken': 'abc123'}", "headers {'apptoken': '<redacted>'}"),
        ('hue {"username": "u", "clientkey": "ABC123"}', 'hue {"username": "u", "clientkey": "<redacted>"}'),
    ],
)
def test_redact_camel_case_and_joined_secret_names(raw, masked):
    out = redact(raw)
    assert out == masked and redact(out) == out


@pytest.mark.parametrize(
    ("raw", "masked"),
    [
        # the other kind of quote and an escaped quote are part of the value, not its end
        ('{"password": "it\'s my dog", "n": 1}', '{"password": "<redacted>", "n": 1}'),
        ("{'password': \"it's my dog\", 'n': 1}", "{'password': \"<redacted>\", 'n': 1}"),
        ('{"password": "a\\"b c", "n": 1}', '{"password": "<redacted>", "n": 1}'),
        ("{'secret': 'a\\'b c', 'n': 1}", "{'secret': '<redacted>', 'n': 1}"),
        ('{"accessToken": "it\'s x", "n": 1}', '{"accessToken": "<redacted>", "n": 1}'),
        ('MAPS_KEY="it\'s x" next', 'MAPS_KEY="<redacted>" next'),
        ('{"password": "", "user": "bob"}', '{"password": "", "user": "bob"}'),
        ('password=\'cut off, "x": 1', "password='<redacted>'"),
    ],
)
def test_redact_quoted_value_ends_at_its_own_quote(raw, masked):
    out = redact(raw)
    assert out == masked and redact(out) == out


def test_redact_camel_case_leaves_counters_and_plain_keys():
    for s in (
        "maxTokens=4096 inputTokens: 12",
        "cacheKey=today sortKey: name",
        "tokenCount=5 secretsFound: 2",
    ):
        assert redact(s) == s


def test_redact_private_key_block():
    body = "MIIEvQIBADANBgkqhkiG9w0BAQEFAASC\nBKcwggSjAgEAAoIBAQC7\n"
    raw = f"loaded -----BEGIN EC PRIVATE KEY-----\n{body}-----END EC PRIVATE KEY----- ok"
    out = redact(raw)
    assert out == "loaded -----BEGIN EC PRIVATE KEY-----<redacted>-----END EC PRIVATE KEY----- ok"
    assert redact(out) == out
    cut = redact(f"pem: -----BEGIN PRIVATE KEY-----\n{body}")  # cut off before the END line
    assert "MIIE" not in cut and "BKcw" not in cut and redact(cut) == cut


def test_redact_keeps_auth_scheme_and_is_idempotent():
    out = redact("Authorization: Bearer abcdef123456")
    assert out == "Authorization: Bearer <redacted>" and redact(out) == out


def test_redact_url_secrets_after_an_earlier_mask():
    # a mask put into a URL by an earlier pass (address, token) must not end the URL for the later ones
    key, long = "k3y-s3cr3t", "A1b2C3d4" * 5
    for url in (
        f"https://api.example/v1/users/sam%40mail.example/items?key={key}",
        f"https://api.example/find?user=sam@mail.example&key={key}",
        f"https://api.example/cb?token=abc123&code={key}",
        f"https://api.example/a?token=abc123&state={long}",
        f"https://api.example/pay?to=DE89370400440532013000&sig={key}",
    ):
        out = redact(f"GET {url} failed")
        assert key not in out and long not in out and "sam" not in out, out
        assert out.startswith("GET https://api.example/") and out.endswith(" failed")
        assert redact(out) == out


def test_filter_masks_args_and_traceback():
    stream = io.StringIO()
    h = logging.StreamHandler(stream)
    h.addFilter(RedactFilter())
    h.setFormatter(logging.Formatter("%(message)s"))
    lg = logging.getLogger("test.redact")
    lg.addHandler(h)
    lg.propagate = False
    try:
        lg.warning("login %s for %s", "token=qx7secretqx7", "me@example.com")
        try:
            raise ValueError("bad password=topsecret")
        except ValueError:
            lg.exception("boom")
    finally:
        lg.removeHandler(h)
        lg.propagate = True
    out = stream.getvalue()
    assert "qx7secretqx7" not in out and "me@example.com" not in out and "topsecret" not in out
    assert "token=<redacted>" in out and "<email>" in out and "ValueError" in out


# --- rotation / setup ---------------------------------------------------------------------------


def test_daily_handler_names_switches_and_prunes(tmp_path, monkeypatch):
    h = DailyFileHandler(tmp_path, keep_days=3)
    h.setFormatter(logging.Formatter("%(message)s"))
    old = tmp_path / "assistant-2020-01-01.log"
    old.write_text("x")
    (tmp_path / "other.log").write_text("keep")
    day = [date(2026, 12, 10)]
    monkeypatch.setattr(h, "_today", lambda: day[0])
    rec = logging.LogRecord("x", logging.INFO, __file__, 1, "first", None, None)
    h.emit(rec)
    day[0] = date(2026, 12, 11)
    h.emit(logging.LogRecord("x", logging.INFO, __file__, 1, "second", None, None))
    h.close()
    assert (tmp_path / "assistant-2026-12-10.log").read_text() == "first\n"
    assert (tmp_path / "assistant-2026-12-11.log").read_text() == "second\n"
    assert not old.exists() and (tmp_path / "other.log").exists()
    (tmp_path / "assistant-2026-12-08.log").write_text("")
    (tmp_path / "assistant-2026-12-09.log").write_text("")
    removed = h.prune(date(2026, 12, 11))
    assert [p.name for p in removed] == ["assistant-2026-12-08.log"]


def test_daily_handler_still_logs_when_an_old_file_cannot_be_deleted(tmp_path, monkeypatch):
    """Windows refuses to delete a file that is open elsewhere (a viewer): the day's first line must land."""
    from pathlib import Path

    h = DailyFileHandler(tmp_path, keep_days=3)
    h.setFormatter(logging.Formatter("%(message)s"))
    held = tmp_path / "assistant-2020-01-01.log"
    held.write_text("x")
    free = tmp_path / "assistant-2020-01-02.log"
    free.write_text("x")
    real = Path.unlink

    def unlink(self, missing_ok=False):
        if self.name == held.name:
            raise PermissionError(13, "in use")
        real(self, missing_ok=missing_ok)

    monkeypatch.setattr(Path, "unlink", unlink)
    monkeypatch.setattr(h, "_today", lambda: date(2026, 12, 10))
    monkeypatch.setattr(h, "handleError", lambda record: pytest.fail("the log line was lost"))
    h.emit(logging.LogRecord("x", logging.INFO, __file__, 1, "first", None, None))
    h.close()
    assert (tmp_path / "assistant-2026-12-10.log").read_text() == "first\n"
    assert held.exists() and not free.exists()


@pytest.fixture
def clean_root():
    root = logging.getLogger()
    saved, level = list(root.handlers), root.level
    yield root
    for h in list(root.handlers):
        if h not in saved:
            root.removeHandler(h)
            h.close()
    for h in saved:
        if h not in root.handlers:
            root.addHandler(h)
    root.setLevel(level)


def test_setup_logging_levels_and_files(tmp_path, clean_root):
    cfg = LoggingConfig(dir=tmp_path, keep_days=5)
    out = io.StringIO()
    stdout, daily, errors = setup_logging(cfg, stream=out)
    assert stdout.level == logging.WARNING and daily.level == logging.INFO and errors.level == logging.ERROR
    assert errors.backupCount == 5 and errors.when == "MIDNIGHT"
    assert logging.getLogger("httpx").level == logging.WARNING
    assert logging.getLogger("httpcore").level == logging.WARNING
    lg = logging.getLogger("personal_claude_assistant.test")
    lg.info("Dashboard: http://127.0.0.1:1/login?token=abc")
    lg.error("failed for me@example.com")
    for h in (daily, errors):
        h.flush()
    today = tmp_path / f"assistant-{datetime.now().date().isoformat()}.log"
    text = today.read_text()
    assert "token=<redacted>" in text and "abc" not in text.split("token=")[1][:3]
    assert "<email>" in (tmp_path / "errors.log").read_text()
    assert "Dashboard" not in (tmp_path / "errors.log").read_text()
    assert "Dashboard" not in out.getvalue() and "<email>" in out.getvalue()


def test_web_server_errors_pass_the_root_logger_masked_and_tracked(tmp_path, clean_root):
    """uvicorn's default log config gives its loggers their own stderr handler and cuts them off from
    the root logger: a request that fails would be written unmasked and never reach errors.log."""
    import uvicorn

    from personal_claude_assistant.wiring.web import server_config

    names = ("uvicorn", "uvicorn.error", "uvicorn.access")
    saved = {n: (list(lg.handlers), lg.propagate, lg.level) for n in names for lg in [logging.getLogger(n)]}
    try:
        for n in names:  # as in a fresh process: an earlier test may have built a default Config
            lg = logging.getLogger(n)
            lg.handlers, lg.propagate = [], True

        async def app(scope, receive, send):  # never served
            return None

        cfg = server_config(app, "127.0.0.1", 0)
        assert (cfg.host, cfg.port, cfg.lifespan, cfg.log_config) == ("127.0.0.1", 0, "off", None)
        assert all(not logging.getLogger(n).handlers and logging.getLogger(n).propagate for n in names)
        setup_logging(LoggingConfig(dir=tmp_path), stream=io.StringIO())
        store = ErrorStore(tmp_path / "state.db")
        clean_root.addHandler(ErrorTracker(store))
        try:
            raise RuntimeError("upstream said no: token=reqsecret1 for me@example.com")
        except RuntimeError:
            logging.getLogger("uvicorn.error").error("Exception in ASGI application\n", exc_info=True)
        logging.getLogger("uvicorn.access").info('127.0.0.1 - "GET /login?token=urlsecret2 HTTP/1.1" 200')
        for h in clean_root.handlers:
            h.flush()
        errors = (tmp_path / "errors.log").read_text()
        assert "Exception in ASGI application" in errors and "token=<redacted> for <email>" in errors
        assert "reqsecret1" not in errors and "urlsecret2" not in errors
        today = (tmp_path / f"assistant-{datetime.now().date().isoformat()}.log").read_text()
        assert "GET /login" not in today  # the access log stays off
        assert [g.component for g in store.top(5)] == ["uvicorn"]  # the error tracker sees it now

        uvicorn.Config(app)  # what the default would do instead
        assert logging.getLogger("uvicorn").handlers and not logging.getLogger("uvicorn").propagate
    finally:
        for n, (handlers, propagate, level) in saved.items():
            lg = logging.getLogger(n)
            lg.handlers, lg.propagate = handlers, propagate
            lg.setLevel(level)


def test_discord_network_reconnect_is_not_a_tracked_error(tmp_path, clean_root):
    """Regression (error #5): DNS failures during a network outage logged by discord.py's reconnect loop
    must not open error groups; other discord errors still must."""
    setup_logging(LoggingConfig(dir=tmp_path), stream=io.StringIO())
    store = ErrorStore(tmp_path / "state.db")
    tracker = ErrorTracker(store)
    clean_root.addHandler(tracker)
    lg = logging.getLogger("discord.client")

    def log(msg: str, exc: Exception) -> None:
        try:
            raise exc
        except Exception:
            lg.exception(msg, 0.94)

    log("Attempting a reconnect in %.2fs", OSError(8, "nodename nor servname provided, or not known"))
    log("Attempting a reconnect in %.2fs", ConnectionError("No route to host"))
    assert store.top(10) == []
    assert "WARNING" in (tmp_path / f"assistant-{datetime.now().date().isoformat()}.log").read_text()
    log("Attempting a reconnect in %.2fs", ValueError("bad payload"))
    log("Gateway failed %s", OSError("down"))
    assert len(store.top(10)) == 2


def test_discord_gateway_503_reconnect_is_not_a_tracked_error(tmp_path, clean_root):
    """Regression (error #13): a 5xx websocket handshake (Discord outage) is retried by discord.py."""
    setup_logging(LoggingConfig(dir=tmp_path), stream=io.StringIO())
    store = ErrorStore(tmp_path / "state.db")
    clean_root.addHandler(ErrorTracker(store))

    class WSServerHandshakeError(Exception):
        status = 503

    class BadRequest(Exception):
        status = 400

    for exc in (WSServerHandshakeError("503"), BadRequest("400")):
        try:
            raise exc
        except Exception:
            logging.getLogger("discord.client").exception("Attempting a reconnect in %.2fs", 1.73)
    assert len(store.top(10)) == 1


def test_log_files_are_readable_by_the_owner_only(tmp_path, clean_root):
    """Logs name devices, people and actions: other accounts on the machine must not read them. A file
    left world-readable by an older version is narrowed when it is opened again."""
    import sys

    if sys.platform == "win32":
        pytest.skip("Windows keeps access rules in ACLs")
    today = tmp_path / f"assistant-{datetime.now().date().isoformat()}.log"
    today.write_text("old line\n", encoding="utf-8")
    today.chmod(0o644)
    _, daily, errors = setup_logging(LoggingConfig(dir=tmp_path), stream=io.StringIO())
    logging.getLogger("personal_claude_assistant.test").error("boom")
    for p in (today, tmp_path / "errors.log"):
        assert p.stat().st_mode & 0o077 == 0, p.name
    assert today.read_text(encoding="utf-8").startswith("old line\n")  # appended, not replaced
    errors.doRollover()
    logging.getLogger("personal_claude_assistant.test").error("again")
    rotated = [p for p in tmp_path.iterdir() if p.name.startswith("errors.log")]
    assert len(rotated) == 2 and all(p.stat().st_mode & 0o077 == 0 for p in rotated)


def test_logging_config_defaults():
    s = Settings()
    assert s.logging.keep_days == 14 and s.logging.level == "INFO" and s.logging.notify_per_hour == 5


# --- fingerprints / grouping --------------------------------------------------------------------


def test_normalize_and_fingerprint():
    a = normalize("timeout after 30 s for job 3f9a1c2b at /Users/x/proj/file.py")
    b = normalize("timeout after 12 s for job 77aa00ff at /Users/y/other/z.py")
    assert a == b and "<n>" in a and "<id>" in a and "<path>" in a
    assert fingerprint("TimeoutError", "job 1 failed") == fingerprint("TimeoutError", "job 2 failed")
    assert fingerprint("TimeoutError", "job 1 failed") != fingerprint("ValueError", "job 1 failed")
    assert fingerprint("", "x 'abc' y") == fingerprint("", "x 'def' y")
    assert "<email>" in normalize("sync for a@b.com failed")


def test_component_names():
    assert component("personal_claude_assistant.calendar_g.client") == "calendar_g"
    assert component("assistant") == "main"
    assert component("discord.gateway") == "discord"


def test_store_groups_by_fingerprint(tmp_path):
    s = ErrorStore(tmp_path / "state.db")
    t0 = datetime(2026, 12, 10, 8, 0).astimezone()
    g1, prev = s.record("cal", "fp", "boom token=x", "Traceback ... password=y", now=t0)
    assert prev is None and g1.count == 1 and "x" not in g1.message.split("token=")[1][:2]
    assert "password=<redacted>" in g1.last_traceback
    g2, prev = s.record("cal", "fp", "boom again", "", now=t0 + timedelta(minutes=5))
    assert g2.id == g1.id and g2.count == 2 and prev == t0
    assert g2.last_traceback == g1.last_traceback  # kept when the repeat has none
    s.record("mail", "fp2", "m" * 500, "t" * 10_000, now=t0)
    big = s.top(10)[1]
    assert len(big.message) <= 300 and len(big.last_traceback) <= 4096
    assert [g.fingerprint for g in s.since(t0 + timedelta(minutes=1))] == ["fp"]


# --- tracker / notifications --------------------------------------------------------------------


def _log_error(tracker: ErrorTracker, name: str, msg: str, exc: Exception | None = None) -> None:
    lg = logging.getLogger(name)
    lg.addHandler(tracker)
    lg.propagate = False
    try:
        if exc is None:
            lg.error(msg)
        else:
            try:
                raise exc
            except Exception:
                lg.exception(msg)
    finally:
        lg.removeHandler(tracker)
        lg.propagate = True


async def test_new_errors_notified_repeats_muted(tmp_path):
    sent: list[str] = []

    async def send(text):
        sent.append(text)

    t = ErrorTracker(ErrorStore(tmp_path / "state.db"), send)
    t.start()
    _log_error(t, "personal_claude_assistant.calendar_g.client", "fetch failed", RuntimeError("HTTP 500"))
    _log_error(t, "personal_claude_assistant.calendar_g.client", "fetch failed", RuntimeError("HTTP 502"))
    await asyncio.sleep(0)
    assert len(sent) == 1
    assert sent[0].startswith("⚠️ calendar_g: fetch failed | RuntimeError: HTTP 500 (×1) · error #1")
    assert t.store.top()[0].count == 2


async def test_requiet_after_24h(tmp_path):
    sent: list[str] = []

    async def send(text):
        sent.append(text)

    store = ErrorStore(tmp_path / "state.db")
    old = datetime.now().astimezone() - timedelta(hours=25)
    store.record("x", fingerprint("", "disk full"), "disk full", now=old)
    t = ErrorTracker(store, send)
    t.start()
    _log_error(t, "personal_claude_assistant.x", "disk full")
    await asyncio.sleep(0)
    assert sent and "(×2)" in sent[0]


async def test_rate_limit_and_muted_count(tmp_path):
    sent: list[str] = []
    clock = [0.0]

    async def send(text):
        sent.append(text)

    t = ErrorTracker(ErrorStore(tmp_path / "state.db"), send, per_hour=5, clock=lambda: clock[0])
    t.start()
    for i in range(8):
        _log_error(t, "personal_claude_assistant.m", f"kind {chr(65 + i)} broke")
    await asyncio.sleep(0)
    assert len(sent) == 5 and t.muted == 3
    clock[0] = 3601
    _log_error(t, "personal_claude_assistant.m", "kind Z broke")
    await asyncio.sleep(0)
    assert len(sent) == 6 and "3 more muted" in sent[-1]


def test_rate_limit_window():
    now = [0.0]
    rl = RateLimit(2, lambda: now[0])
    assert rl.allow() and rl.allow() and not rl.allow()
    now[0] = 3600
    assert rl.allow()


async def test_errors_while_notifying_are_not_notified(tmp_path):
    calls: list[str] = []
    t: ErrorTracker

    async def send(text):
        calls.append(text)
        # the channel fails and logs an error of its own while sending
        _log_error(t, "personal_claude_assistant.channels.discord_ch", "send failed: 500")
        raise RuntimeError("discord down")

    t = ErrorTracker(ErrorStore(tmp_path / "state.db"), send)
    t.start()
    _log_error(t, "personal_claude_assistant.x", "first problem")
    for _ in range(3):
        await asyncio.sleep(0)
    assert len(calls) == 1
    kinds = {g.component for g in t.store.top()}
    assert kinds == {"x", "channels"}  # the nested error is recorded, just not announced


def test_emit_without_loop_or_send_only_records(tmp_path):
    t = ErrorTracker(ErrorStore(tmp_path / "state.db"))
    _log_error(t, "personal_claude_assistant.y", "nobody listens")
    assert t.store.top()[0].count == 1


def test_note_text_is_short():
    store_row = SimpleNamespace(component="mail", message="x " * 300, count=3, id=7)
    text = note_text(store_row)  # type: ignore[arg-type]
    assert text.startswith("⚠️ mail: ") and "(×3) · error #7" in text and len(text) < 200


def test_note_text_hides_home_folder_and_coordinates():
    msg = r"no route from 52.123456, 13.987654; see /Users/someone/app/x.py and C:\Users\someone\y.py"
    text = note_text(SimpleNamespace(component="drive", message=msg, count=1, id=1))  # type: ignore[arg-type]
    assert "no route from <coords>; see ~/app/x.py and ~\\y.py" in text


def test_hide_home_covers_windows_paths_as_error_messages_show_them():
    from personal_claude_assistant.diagnostics.redact import hide_home

    # OSError puts the repr of the path into its text: every backslash doubled
    err = str(FileNotFoundError(2, "No such file or directory", r"C:\Users\someone\app\x.py"))
    assert "\\\\" in err
    assert hide_home(err, home="/nonexistent") == r"[Errno 2] No such file or directory: '~\\app\\x.py'"
    # a home folder outside C:\Users is only known through `home`
    other = repr(r"D:\Profiles\someone\app")
    assert hide_home(other, home=r"D:\Profiles\someone") == r"'~\\app'"
    assert hide_home(r"D:\Profiles\someone\app", home=r"D:\Profiles\someone") == r"~\app"
    for same in ("see //example.org/home", "a\\\\b", "https://example.org/Users"):
        assert hide_home(same, home="/nonexistent") == same


def test_hide_personal_keeps_ordinary_numbers():
    from personal_claude_assistant.diagnostics.redact import hide_personal

    for s in ("took 1.5 s, 2.25 MB", "version 1.2.3, build 10.0.1", "ratio 0.75/0.25", "at 10:30, 12.5 °C"):
        assert hide_personal(s, home="/nonexistent") == s
    for s in ("lat=<coord>", "latency: 12.345 ms", "lon=7 lat: 52.1", "plat=52.12345"):
        assert hide_personal(s, home="/nonexistent") == s
    for s in ("at 2026-12-10T08:00:00+0100 ok", "delta +1234 lines, 1e+12345678", "sum 5+12345678901"):
        assert hide_personal(s, home="/nonexistent") == s
    for s in ("at 08:15:30, 10:20:30:40", "net fd7a:115c:a1e0::/48", "id 2026-12-10-11-12", "aa:bb:cc:dd:ee"):
        assert hide_personal(s, home="/nonexistent") == s


def test_hide_home_masks_windows_paths_also_with_doubled_backslashes():
    """An error text shows a Windows path as its repr (`'C:\\\\Users\\\\name\\\\x'`), JSON does the same."""
    from personal_claude_assistant.diagnostics.redact import hide_home

    name = "sample" + "user"
    plain = f"C:\\Users\\{name}\\app\\x.py"
    assert hide_home(f"open {plain}", home="/nonexistent") == "open ~\\app\\x.py"
    escaped = str(FileNotFoundError(2, "No such file", plain))  # "[Errno 2] No such file: 'C:\\\\Users…'"
    assert "\\\\" in escaped and name not in hide_home(escaped, home="/nonexistent")
    assert hide_home(f"C:/Users/{name}/app", home="/nonexistent") == "~/app"
    assert hide_home("see /api/homes/x", home="/nonexistent") == "see /api/homes/x"


def test_hide_personal_masks_hardware_addresses():
    from personal_claude_assistant.diagnostics.redact import hide_personal

    raw = "speaker box: not yet (Device AA:BB:CC:0D:1E:2F not available), host aa-bb-cc-0d-1e-2f."
    out = hide_personal(raw, home="/nonexistent")
    assert out == "speaker box: not yet (Device <mac> not available), host <mac>."
    assert hide_personal(out, home="/nonexistent") == out


@pytest.mark.parametrize(
    ("raw", "masked"),
    [
        ("fix lat=52.123456 lon=-13.987654 acc=12", "fix lat=<coord> lon=<coord> acc=12"),
        ('{"latitude": 52.1234, "longitude": 13.9876}', '{"latitude": <coord>, "longitude": <coord>}'),
        ("point lng: 13.987 ok", "point lng: <coord> ok"),
        ("login for +49 151 2345678 failed", "login for <phone> failed"),
        ("sms to +4915123456789, retry", "sms to <phone>, retry"),
        ("call (+1 555-010-9999)", "call (<phone>)"),
        ("sms to 0151 2345678 failed", "sms to <phone> failed"),
        ("call 0171/2345678, then 016012345678.", "call <phone>, then <phone>."),
    ],
)
def test_hide_personal_masks_named_coordinates_and_phone_numbers(raw, masked):
    from personal_claude_assistant.diagnostics.redact import hide_personal

    out = hide_personal(raw, home="/nonexistent")
    assert out == masked and hide_personal(out, home="/nonexistent") == out


def test_hide_personal_leaves_numbers_that_only_resemble_a_mobile_number():
    from personal_claude_assistant.diagnostics.redact import hide_personal

    for s in (
        "2026-12-13 01:59:23 job 0151 took 2345678 ms",
        "run 20260115 123456 rows, ratio 0.0160123456",
        "order 0301 2345678 and code 0151 234",
        "file build-0151-2345678.log at 12:0151234567",
    ):
        assert hide_personal(s, home="/nonexistent") == s


# --- /errors, doctor ----------------------------------------------------------------------------


def test_format_errors(tmp_path):
    s = ErrorStore(tmp_path / "state.db")
    now = datetime.now().astimezone()
    for _ in range(3):
        s.record("calendar_g", "a", "fetch failed | HTTPStatusError: 500", now=now)
    s.record("mail_listener", "b", "IMAP login failed", now=now)
    text = format_errors(s.since(now - timedelta(hours=24)), 24, now)
    lines = text.splitlines()
    assert lines[0] == "**Errors (last 24 h)** — 2 kinds, 4 events"
    assert lines[1].startswith("`#1` calendar_g ×3 · ") and "HTTPStatusError" in lines[1]
    assert format_errors([], 6) == "No errors in the last 6 h. ✓"
    s.record("driving", "c", "no route from 52.123456,13.987654 in /home/someone/app/x.py", now=now)
    text = format_errors(s.since(now - timedelta(hours=24)), 24, now)
    assert "no route from <coords> in ~/app/x.py" in text and "someone" not in text


def test_parse_hours():
    assert parse_hours("") == 24 and parse_hours("6") == 6 and parse_hours("2h") == 2
    assert parse_hours("x") == 24 and parse_hours("0") == 1 and parse_hours("99999") == 720


async def test_errors_command(tmp_path):
    s = ErrorStore(tmp_path / "state.db")
    s.record("x", "a", "old", now=datetime.now().astimezone() - timedelta(hours=30))
    handle = errors_command(s)
    assert "No errors" in await handle(None, "")
    assert "old" in await handle(None, "48")


async def test_doctor_errors_check(tmp_path):
    s = ErrorStore(tmp_path / "state.db")
    c = await check_errors(s, fail_above=2)
    assert c.ok and "none" in c.detail
    for _ in range(3):
        s.record("calendar_g", "a", "boom")
    c = await check_errors(s, fail_above=2)
    assert not c.ok and "3 errors" in c.detail and "calendar_g ×3" in c.detail and c.fix_hint
    settings = Settings(data_dir=tmp_path)
    assert "Errors" in build_checks(settings, {}, errors=s)
    assert "Errors" not in build_checks(settings, {})


# --- debug bundle -------------------------------------------------------------------------------


def test_bundle_masks_everything(tmp_path):
    (tmp_path / ".env").write_text("DISCORD_TOKEN=abc.def\n# c\nZEPP_PASSWORD=\n")
    s = ErrorStore(tmp_path / "state.db")
    s.record("cal", "a", "fetch failed for me@example.com", "Traceback\n  token=zzz\nRuntimeError")
    job = SimpleNamespace(
        id="j1",
        agent="coder",
        mode="build",
        task="do it " + "y" * 400,
        error="auth failed Bearer abcdefghijkl",
        updated_at="2026-12-10T08:00:00",
    )
    cfg = mask_config(
        {
            "channels": {"discord": {"allowed_users": [123456789012345678], "token": "t0k"}},
            "dashboard": {"port": 8787},
            "zepp": {"password": ""},
            "transit": {"home": "Sample Street 7", "home_stop_id": None, "enabled": True},
            "location": {"zones": [{"name": "home", "lat": 52.123456, "lon": 13.987654, "radius_m": 150}]},
            "weather": {"city": "Testville"},
            "calendar": {"calendars": ["family-cal-id"]},
            "security": {"extra_patterns": ["Firstname Lastname", r"192\.168\.7\.\d+"], "enabled": True},
            "routines": {
                "football": [{"team": "Sample FC", "leagues": ["bl1"]}],
                "stocks": [{"symbol": "SMPL.DE"}],
                "delegations": [{"name": "monthly", "goal": "Send the private list"}],
            },
            "mail_listener": {"replies": {"company_aliases": {"SampleCorp": ["ats.example"]}}},
            "lidl": {"item_map": {"sample milk": "Milch"}, "country": "DE"},
            "expenses": {"category_rules": {"pets": ["rexdog"]}},
            "spotify": {
                "default_device": "Firstname's laptop",
                "speakers": [{"name": "box", "address": "AA:BB:CC:00:11", "host_address": "AA:BB:CC:33:44"}],
            },
            "instance": {"name": "main", "person": "Firstname", "admin_name": "Othername", "role": "user"},
            "dashboard_links": {"public_url": "https://box.tail-sample.ts.net"},
            "mail_triage": {
                "redact_names": ["Firstname", "Kidname"],
                "known_senders": ["@employer.example"],
                "addresses": ["second@mail.example"],
                "archive_folders": ["Archive"],
            },
            "mealplan": {"partner": "othername", "ask_partner": True},
            "us": {"presence": {"partner_zone": "Othername's flat", "share": False}},
        }
    )
    assert cfg["mail_triage"] == {
        "redact_names": "<2 entries>",
        "known_senders": "<1 entries>",
        "addresses": "<1 entries>",
        "archive_folders": ["Archive"],
    }
    assert cfg["mealplan"] == {"partner": "<set>", "ask_partner": True}
    assert cfg["us"]["presence"] == {"partner_zone": "<set>", "share": False}
    assert cfg["instance"] == {"name": "main", "person": "<set>", "admin_name": "<set>", "role": "user"}
    assert cfg["spotify"]["speakers"] == [{"name": "box", "address": "<set>", "host_address": "<set>"}]
    assert cfg["dashboard_links"]["public_url"] == "<set>"
    assert cfg["security"] == {"extra_patterns": "<2 entries>", "enabled": True}
    assert set(cfg["routines"].values()) == {"<1 entries>"} and len(cfg["routines"]) == 3
    assert cfg["mail_listener"]["replies"]["company_aliases"] == "<1 entries>"
    assert cfg["lidl"] == {"item_map": "<1 entries>", "country": "DE"}
    assert cfg["expenses"]["category_rules"] == "<1 entries>" and cfg["spotify"]["default_device"] == "<set>"
    assert cfg["channels"]["discord"]["token"] == "<set>" and cfg["zepp"]["password"] == "<empty>"
    assert cfg["transit"] == {"home": "<set>", "home_stop_id": "<empty>", "enabled": True}
    assert cfg["location"]["zones"] == [{"name": "home", "lat": "<set>", "lon": "<set>", "radius_m": 150}]
    assert cfg["weather"]["city"] == "<set>" and cfg["calendar"]["calendars"] == ["<set>"]
    s.record("drive", "b", "route 52.123456,13.987654:52.400001,13.100002 failed in /home/someone/app/x.py")
    text = build_bundle(
        errors_log=["2026-12-10 ERROR x: GET https://h/c/a%40b.com?token=qqq failed"],
        groups=s.top(10),
        failed_jobs=[job],
        config=cfg,
        env=env_keys(tmp_path / ".env"),
        vers={"python": "3.12"},
        head="abc1234",
        home="/Users/someone",
    )
    leaks = ("me@example.com", "zzz", "qqq", "abcdefghijkl", "t0k", "abc.def", "123456789012345678")
    for leak in (*leaks, "52.1234", "13.9876", "13.1000", "someone", "Sample Street", "Testville", "family"):
        assert leak not in text, leak
    for leak in ("Othername", "AA:BB", "tail-sample"):
        assert leak not in text, leak
    for leak in ("Firstname", "192", "Sample FC", "SMPL", "private list", "SampleCorp", "sample milk", "rex"):
        assert leak not in text, leak
    assert "route <coords>:<coords> failed in ~/app/x.py" in text
    assert "DISCORD_TOKEN (set)" in text and "ZEPP_PASSWORD (empty)" in text
    assert "## Failed jobs" in text and "`j1` coder · mode build" in text and "y" * 201 not in text
    assert "git HEAD: abc1234" in text and "port: 8787" in text


def test_bundle_config_hides_mail_names_device_and_flag_values():
    cfg = mask_config(
        {
            "mail_triage": {
                "redact_names": ["Firstname Lastname", "Othername"],
                "known_senders": ["@club.example", "boss@corp.example"],
                "addresses": ["second@mail.example"],
                "folders": ["INBOX"],
            },
            "spotify": {"after_briefing": {"device": "Firstname's speaker", "playlist": "morning"}},
            "mcp_servers": {
                "notes": {
                    "command": "npx",
                    "args": [
                        "-y",
                        "notes-server",
                        "--api-key",
                        "s3cr3t",
                        "--token=inline1",
                        "--port",
                        "9000",
                    ],
                    "env": {"NOTES_TOKEN": "envsecret"},
                }
            },
        }
    )
    assert cfg["mail_triage"] == {
        "redact_names": "<2 entries>",
        "known_senders": "<2 entries>",
        "addresses": "<1 entries>",
        "folders": ["INBOX"],
    }
    assert cfg["spotify"]["after_briefing"] == {"device": "<set>", "playlist": "morning"}
    notes = cfg["mcp_servers"]["notes"]
    # the value after a secret-looking flag goes; ordinary flags and their values stay readable
    assert notes["args"] == ["-y", "notes-server", "--api-key", "<set>", "--token=inline1", "--port", "9000"]
    assert notes["env"] == {"NOTES_TOKEN": "<set>"}
    text = build_bundle(
        errors_log=[], groups=[], failed_jobs=[], config=cfg, env=[], vers={}, head="abc1234", home="/x"
    )
    for leak in ("Firstname", "Othername", "club.example", "corp.example", "s3cr3t", "inline1", "envsecret"):
        assert leak not in text, leak
    assert "notes-server" in text and "9000" in text


def test_hide_names_whole_words_and_lower_case_only_in_paths():
    from personal_claude_assistant.diagnostics.redact import hide_names

    names = ["Pat Example", "Will", "Main", ""]
    text = "briefing for Pat failed; EXAMPLE, PAT in /srv/jarvis/pat/data, mail pat@host; Patricia stays"
    assert hide_names(text, names) == (
        "briefing for <name> failed; <name>, <name> in /srv/jarvis/<name>/data, mail pat@host; Patricia stays"
    )
    # a lower-case word that only looks like a name stays readable; an instance name is no person
    assert hide_names("it will retry on main, Will said", names) == "it will retry on main, <name> said"
    assert hide_names("origin/main and /home/x/will/", names) == "origin/main and /home/x/<name>/"
    assert hide_names("nothing to hide", []) == "nothing to hide"
    assert hide_names(hide_names(text, names), names) == hide_names(text, names)  # idempotent


def test_write_bundle_hides_the_names_the_settings_already_know(tmp_path, monkeypatch):
    from personal_claude_assistant.config import InstanceConfig, MailTriageConfig, MealPlanConfig
    from personal_claude_assistant.diagnostics.bundle import known_names, write_bundle

    monkeypatch.setenv("HOME", str(tmp_path))
    base, logs = tmp_path / "base", tmp_path / "logs"
    base.mkdir()
    logs.mkdir()
    (logs / "errors.log").write_text(
        "ERROR birthdays: no contact for Zedfirst Zedlast\nERROR us: message to quinn failed for Robin\n"
        "ERROR x: cannot read /srv/jarvis/quinn/data/state.db\n"
    )
    settings = Settings(
        base_dir=base,
        data_dir=tmp_path / "data",
        logging=LoggingConfig(dir=logs),
        mail_triage=MailTriageConfig(redact_names=["Zedfirst Zedlast"]),
        instance=InstanceConfig(name="main", person="Robin", admin_name="Robin"),
        mealplan=MealPlanConfig(partner="quinn"),
    )
    assert known_names(settings) == ["Zedfirst Zedlast", "Robin", "Robin", "quinn"]
    assert known_names(object()) == []
    (tmp_path / "data").mkdir()
    text = write_bundle(settings).read_text()
    for leak in ("Zedfirst", "Zedlast", "Robin", "quinn"):
        assert leak not in text, leak
    assert "no contact for <name>\n" in text and "/jarvis/<name>/data/state.db" in text
    assert "message to <name> failed for <name>" in text
    assert "name: main" in text  # the instance name itself stays


def test_write_bundle_file_has_no_secrets(tmp_path, monkeypatch):
    from personal_claude_assistant.config import TransitConfig
    from personal_claude_assistant.diagnostics.bundle import write_bundle

    home = tmp_path / "fakehome" / "zedperson"
    home.mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    base = tmp_path / "base"
    base.mkdir()
    (base / ".env").write_text("ANTHROPIC_API_KEY=sk-live-ENVVALUE99\nDISCORD_TOKEN=envtok.ZZ\n")
    logs = tmp_path / "logs"
    logs.mkdir()
    (logs / "errors.log").write_text(
        f"ERROR boom user 123456789012345678 in {home}/app/x.py token=logtok77\n"
    )
    settings = Settings(
        base_dir=base,
        data_dir=tmp_path / "data",
        logging=LoggingConfig(dir=logs),
        discord_token="discord.cfg.secret",
        plugins={
            "p": {"api_key": "plugin-key-1", "password": "pw-hunter2", "user_id": "u-4242"},
            "m": {"token": "mcp-tok-5", "cookie": "ck-6"},
        },
        transit=TransitConfig(home="Secret Street 9"),
    )
    (tmp_path / "data").mkdir()
    out = write_bundle(settings)
    text = out.read_text()
    assert out.parent == tmp_path / "data" / "debug"
    for leak in (
        "sk-live-ENVVALUE99",
        "envtok.ZZ",
        "discord.cfg.secret",
        "plugin-key-1",
        "pw-hunter2",
        "u-4242",
        "mcp-tok-5",
        "ck-6",
        "Secret Street",
        "logtok77",
        "123456789012345678",
        "zedperson",
        str(home),
    ):
        assert leak not in text, leak
    assert "ANTHROPIC_API_KEY (set)" in text and "DISCORD_TOKEN (set)" in text
    assert "<set>" in text


def test_write_bundle_is_private_and_drops_old_bundles(tmp_path):
    import os
    import sys
    from datetime import datetime, timedelta

    from personal_claude_assistant.diagnostics.bundle import KEEP_DAYS, write_bundle

    data = tmp_path / "data"
    debug = data / "debug"
    debug.mkdir(parents=True)
    now = datetime.now().astimezone()
    old, recent, other = debug / "bundle-old.md", debug / "bundle-recent.md", debug / "applied.json"
    for p, age in ((old, KEEP_DAYS + 1), (recent, KEEP_DAYS - 1), (other, KEEP_DAYS + 1)):
        p.write_text("x")
        ts = (now - timedelta(days=age)).timestamp()
        os.utime(p, (ts, ts))
    settings = Settings(base_dir=tmp_path, data_dir=data, logging=LoggingConfig(dir=tmp_path / "logs"))
    out = write_bundle(settings, now=now)
    assert out.is_file() and not old.exists()
    assert recent.exists() and other.exists()  # young bundles and other files stay
    if sys.platform != "win32":
        assert out.stat().st_mode & 0o077 == 0


def test_redact_filter_masks_stack_info_and_survives_bad_message():
    f = RedactFilter()
    rec = logging.LogRecord("x", logging.ERROR, __file__, 1, "msg", None, None)
    rec.stack_info = "stack token=stk123"
    assert f.filter(rec)
    assert "stk123" not in rec.stack_info

    class Boom:
        def __str__(self):
            raise RuntimeError("no str")

    bad = logging.LogRecord("x", logging.ERROR, __file__, 1, "%s", (Boom(),), None)
    assert f.filter(bad) in (True, False)  # must not raise
