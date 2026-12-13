"""Logging setup: daily file `assistant-YYYY-MM-DD.log`, rotated `errors.log`, quiet stdout, redaction."""

from __future__ import annotations

import contextlib
import logging
import logging.handlers
import os
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import TextIO

from .redact import RedactFilter

FORMAT = "%(asctime)s %(levelname)-7s %(name)s: %(message)s"
PREFIX = "assistant"
ERRORS_FILE = "errors.log"
NOISY = ("httpx", "httpcore", "discord", "urllib3", "hpack")
"""Loggers lowered to WARNING (httpx/httpcore request lines carry calendar ids and emails)."""
RECONNECT_LOGGERS = ("discord.client", "discord.shard")
"""discord.py loggers whose "Attempting a reconnect" records are downgraded on network errors."""


def _is_server_error(exc: BaseException | None) -> bool:
    """True for aiohttp handshake/response errors carrying a 5xx `status` (Discord gateway outage)."""
    status = getattr(exc, "status", None)
    return isinstance(status, int) and 500 <= status < 600


class NetworkReconnectFilter(logging.Filter):
    """Downgrades discord.py's "Attempting a reconnect" ERROR to WARNING when the cause is a network/DNS
    failure (OSError, incl. aiohttp connector errors): the library retries by itself, so an offline
    Mac must not open error groups. Other errors pass unchanged."""

    def filter(self, record: logging.LogRecord) -> bool:
        exc = record.exc_info[1] if record.exc_info else None
        if (
            record.levelno >= logging.ERROR
            and (isinstance(exc, OSError) or _is_server_error(exc))
            and str(record.msg).startswith("Attempting a reconnect")
        ):
            record.levelno, record.levelname = logging.WARNING, "WARNING"
        return True


def install_reconnect_filter() -> None:
    """Adds NetworkReconnectFilter (once) to the discord.py reconnect loggers."""
    for name in RECONNECT_LOGGERS:
        lg = logging.getLogger(name)
        if not any(isinstance(f, NetworkReconnectFilter) for f in lg.filters):
            lg.addFilter(NetworkReconnectFilter())


def open_private(path: Path, encoding: str = "utf-8", errors: str | None = None, mode: str = "a") -> TextIO:
    """Opens a log file for appending (`mode="w"`: replacing), readable by its owner only. Logs are masked
    for secrets but still name devices, people and what was done, so other accounts on the machine should
    not read them. A file from before this rule is narrowed too. (Windows keeps access rules in ACLs: no
    effect there.)"""
    stream = open(  # noqa: SIM115 - the handler keeps it open
        path, mode, encoding=encoding, errors=errors, opener=lambda p, flags: os.open(p, flags, 0o600)
    )
    with contextlib.suppress(OSError):
        os.chmod(path, 0o600)
    return stream


class PrivateRotatingFileHandler(logging.handlers.TimedRotatingFileHandler):
    """`TimedRotatingFileHandler` with owner-only files (a rotated file keeps the mode: it is renamed)."""

    def _open(self) -> TextIO:
        return open_private(Path(self.baseFilename), self.encoding or "utf-8", self.errors)


class DailyFileHandler(logging.Handler):
    """Writes to `<dir>/<prefix>-YYYY-MM-DD.log`, new file at local midnight; keeps `keep_days` files."""

    def __init__(self, directory: Path, keep_days: int = 14, prefix: str = PREFIX) -> None:
        super().__init__()
        self.dir = Path(directory)
        self.keep_days = keep_days
        self.prefix = prefix
        self._day: date | None = None
        self._stream: TextIO | None = None

    def path_for(self, day: date) -> Path:
        return self.dir / f"{self.prefix}-{day.isoformat()}.log"

    def _today(self) -> date:
        return datetime.now().date()

    def _open(self, day: date) -> None:
        if self._stream is not None:
            self._stream.close()
        self.dir.mkdir(parents=True, exist_ok=True)
        self._stream = open_private(self.path_for(day))
        self._day = day
        self.prune(day)

    def prune(self, today: date) -> list[Path]:
        """Deletes daily files older than `keep_days` (today counts as day 1)."""
        cutoff = today - timedelta(days=max(self.keep_days, 1) - 1)
        removed = []
        for p in self.dir.glob(f"{self.prefix}-????-??-??.log"):
            try:
                day = date.fromisoformat(p.stem[len(self.prefix) + 1 :])
            except ValueError:
                continue
            if day < cutoff:
                try:
                    p.unlink(missing_ok=True)
                except OSError:  # Windows: open in a viewer; it goes on a later day, the log line still lands
                    continue
                removed.append(p)
        return removed

    def emit(self, record: logging.LogRecord) -> None:
        try:
            msg = self.format(record)
            self.acquire()
            try:
                day = self._today()
                if day != self._day or self._stream is None:
                    self._open(day)
                assert self._stream is not None
                self._stream.write(msg + "\n")
                self._stream.flush()
            finally:
                self.release()
        except Exception:
            self.handleError(record)

    def close(self) -> None:
        self.acquire()
        try:
            if self._stream is not None:
                self._stream.close()
                self._stream = None
        finally:
            self.release()
        super().close()


def apply_redaction(logger: logging.Logger | None = None) -> None:
    """Adds the RedactFilter (once) to every handler of `logger` (default: root)."""
    for h in (logger or logging.getLogger()).handlers:
        if not any(isinstance(f, RedactFilter) for f in h.filters):
            h.addFilter(RedactFilter())


def setup_logging(cfg, verbose: bool = False, stream: TextIO | None = None) -> list[logging.Handler]:
    """Replaces the root handlers: stdout (cfg.stdout_level), daily file (cfg.level), errors.log (ERROR+).

    `cfg`: config.LoggingConfig. Handlers already attached that are not stream/file handlers (dashboard log
    buffer, error tracker) are kept and get the redaction filter too. Returns the handlers it added."""
    root = logging.getLogger()
    for h in list(root.handlers):
        if type(h) in (logging.StreamHandler, DailyFileHandler, PrivateRotatingFileHandler):
            root.removeHandler(h)
            h.close()
    fmt = logging.Formatter(FORMAT)
    out = logging.StreamHandler(stream or sys.stdout)
    out.setLevel(logging.DEBUG if verbose else getattr(logging, cfg.stdout_level))
    daily = DailyFileHandler(cfg.dir, cfg.keep_days)
    daily.setLevel(logging.DEBUG if verbose else getattr(logging, cfg.level))
    Path(cfg.dir).mkdir(parents=True, exist_ok=True)
    errors = PrivateRotatingFileHandler(
        Path(cfg.dir) / ERRORS_FILE, when="midnight", backupCount=cfg.keep_days, encoding="utf-8"
    )
    errors.setLevel(logging.ERROR)
    added: list[logging.Handler] = [out, daily, errors]
    for h in added:
        h.setFormatter(fmt)
        root.addHandler(h)
    root.setLevel(logging.DEBUG if verbose else min(getattr(logging, cfg.level), logging.INFO))
    for name in NOISY:
        logging.getLogger(name).setLevel(logging.WARNING)
    install_reconnect_filter()
    apply_redaction(root)
    return added
