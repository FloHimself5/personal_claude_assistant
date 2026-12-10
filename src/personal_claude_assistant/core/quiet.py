"""Quiet hours: a daily local-time window (may wrap midnight) in which proactive posts wait."""

from __future__ import annotations

from datetime import datetime, time


def parse_hhmm(text: str) -> time:
    try:
        h, m = text.strip().split(":")
        return time(int(h), int(m))
    except ValueError:
        raise ValueError(f"Invalid time '{text}': use HH:MM.") from None


class QuietHours:
    def __init__(self, start: str, end: str) -> None:
        self.start, self.end = parse_hhmm(start), parse_hhmm(end)

    def active(self, now: datetime) -> bool:
        t = now.time()
        if self.start == self.end:
            return False
        if self.start < self.end:
            return self.start <= t < self.end
        return t >= self.start or t < self.end
