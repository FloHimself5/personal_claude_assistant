"""Show a reply while it is being written: post a message, then edit it as more text arrives.

Channel-agnostic: needs only `send` and `edit` from the Channel protocol (plus an optional
`message_limit` attribute and `delete_message` method)."""

from __future__ import annotations

import logging
import time
from collections.abc import Callable

from ..channels.text import split_message
from .interfaces import Channel, OutgoingMessage

log = logging.getLogger(__name__)

CURSOR = " ▌"
DEFAULT_LIMIT = 2000


def can_stream(channel: Channel) -> bool:
    return callable(getattr(channel, "edit", None))


class StreamWriter:
    """Feed it the accumulated reply text with `update`; call `finish` with the final text.

    The first message goes out once the text has `min_chars` characters or `first_delay` seconds passed
    since the first text (so a tiny reply is never streamed, just sent once by the caller). Later
    updates edit it at most every `min_interval` seconds, with a cursor at the end. Text beyond the
    channel's limit continues in a new message."""

    def __init__(
        self,
        channel: Channel,
        chat_id: str,
        reply_to: str | None = None,
        *,
        clock: Callable[[], float] = time.monotonic,
        min_chars: int = 40,
        first_delay: float = 0.8,
        min_interval: float = 1.2,
        limit: int | None = None,
    ) -> None:
        self.channel = channel
        self.chat_id = chat_id
        self.reply_to = reply_to
        self.clock = clock
        self.min_chars = min_chars
        self.first_delay = first_delay
        self.min_interval = min_interval
        size = limit or getattr(channel, "message_limit", None) or DEFAULT_LIMIT
        self._split_limit = size - len(CURSOR)
        self._ids: list[str] = []
        self._shown: list[str] = []
        self._first_text_at: float | None = None
        self._last_op: float | None = None
        self.broken = False

    @property
    def message_ids(self) -> list[str]:
        return list(self._ids)

    @property
    def started(self) -> bool:
        return bool(self._ids)

    async def update(self, text: str) -> None:
        if self.broken or not text.strip():
            return
        now = self.clock()
        if self._first_text_at is None:
            self._first_text_at = now
        if not self._ids:
            if len(text.strip()) < self.min_chars and now - self._first_text_at < self.first_delay:
                return
        elif self._last_op is not None and now - self._last_op < self.min_interval:
            return
        chunks = split_message(text, self._split_limit)
        chunks[-1] += CURSOR
        await self._show(chunks)
        self._last_op = self.clock()

    async def finish(self, text: str) -> bool:
        """Turn the streamed messages into exactly `text`. False when nothing usable was streamed (the
        caller then sends the reply the normal way; leftover partial messages are removed)."""
        chunks = split_message(text, self._split_limit)
        if not self._ids:
            return False
        if self.broken or not chunks:
            await self.discard()
            return False
        await self._show(chunks)
        if self.broken:
            await self.discard()
            return False
        return True

    async def discard(self) -> None:
        """Remove the partial messages (best effort; channels without delete keep them)."""
        delete = getattr(self.channel, "delete_message", None)
        for mid in self._ids:
            if delete is None:
                break
            try:
                await delete(self.chat_id, mid)
            except Exception:
                log.warning("could not delete partial message %s", mid, exc_info=True)
        self._ids.clear()
        self._shown.clear()

    async def _show(self, chunks: list[str]) -> None:
        try:
            for i, chunk in enumerate(chunks):
                if i < len(self._ids):
                    if self._shown[i] != chunk:
                        if not await self.channel.edit(self.chat_id, self._ids[i], chunk):
                            self.broken = True
                            return
                        self._shown[i] = chunk
                    continue
                reply_to = self.reply_to if not self._ids else None
                ids = await self.channel.send(OutgoingMessage(self.chat_id, chunk, reply_to=reply_to))
                if not ids:
                    self.broken = True
                    return
                self._ids.append(ids[-1])
                self._shown.append(chunk)
            extra = self._ids[len(chunks) :]
            if extra:
                del self._ids[len(chunks) :], self._shown[len(chunks) :]
                delete = getattr(self.channel, "delete_message", None)
                for mid in extra:
                    if delete is not None:
                        await delete(self.chat_id, mid)
        except Exception:
            log.warning("streaming reply failed; falling back to a normal send", exc_info=True)
            self.broken = True
