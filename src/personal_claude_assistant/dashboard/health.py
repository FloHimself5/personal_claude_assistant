"""In-memory ring buffer of recent log records for the dashboard health panel."""

from __future__ import annotations

import logging
from collections import deque
from dataclasses import dataclass
from datetime import datetime

MAX_LINE = 300


@dataclass(frozen=True)
class LogLine:
    ts: datetime
    level: int
    name: str
    text: str


class LogBuffer(logging.Handler):
    def __init__(self, capacity: int = 500) -> None:
        super().__init__(level=logging.INFO)
        self.lines: deque[LogLine] = deque(maxlen=capacity)
        self.seq = 0

    def emit(self, record: logging.LogRecord) -> None:
        try:
            text = record.getMessage()
            if record.exc_info and record.exc_info[0]:
                text += " | " + record.exc_info[0].__name__
        except Exception:
            return
        text = " ".join(text.split())[:MAX_LINE]
        self.lines.append(LogLine(datetime.fromtimestamp(record.created), record.levelno, record.name, text))
        self.seq += 1

    def recent(self, n: int, min_level: int = logging.INFO) -> list[LogLine]:
        """Newest first."""
        return [ln for ln in reversed(self.lines) if ln.level >= min_level][:n]


_buffer: LogBuffer | None = None


def install_log_buffer() -> LogBuffer:
    """Attach (once) a LogBuffer to the root logger and return it."""
    global _buffer
    if _buffer is None:
        _buffer = LogBuffer()
        logging.getLogger().addHandler(_buffer)
    return _buffer
