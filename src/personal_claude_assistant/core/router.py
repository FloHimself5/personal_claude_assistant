"""Routes incoming messages: allowlist → commands → master agent, one turn at a time per chat."""

from __future__ import annotations

import asyncio
import logging
from collections import defaultdict
from collections.abc import Awaitable, Callable
from dataclasses import replace
from datetime import datetime
from typing import TYPE_CHECKING

from .agent import AgentRunner
from .interfaces import (
    ActionCallback,
    Card,
    CardSent,
    Channel,
    CommandHandler,
    IncomingMessage,
    OutgoingMessage,
    send_with_actions,
)
from .streaming import StreamWriter, can_stream

if TYPE_CHECKING:
    from ..calendar_g.client import GoogleCalendarClient
    from ..context.service import ContextService
    from ..delegation.bridge import ChatBridge
    from ..football.service import FootballService
    from ..media.processor import MediaProcessor
    from ..portfolio.service import PortfolioService
    from ..routines.service import RoutineService
    from ..todos.store import TodoStore
    from ..tts.service import TtsService
    from ..usage.credits import CreditService

log = logging.getLogger(__name__)

HELP = (
    "Commands:\n`/new` summarize to notes, then start fresh\n`/model [alias|default]` show or switch model\n"
    "`/status` model, session, tokens, cost\n`/todos` open todos\n`/done <id>` complete a todo\n"
    "`/tasks` list delegated tasks · `/rules` tool rules\nReply to a [task] message to answer or follow up.\n"
    "`/cancel <id>` cancel a task\n`/routines` scheduled messages · `/routine run <id|name>`\n"
    "`/credits [add <amt> [note]|set <remaining> [note]|undo]` extra-usage credits\n"
    "`/portfolio [set|buy|sell <sym|ISIN> <qty> <price> | remove <sym>]` holdings, P/L\n"
    "`/calendar [today|tomorrow|week]` agenda · `/football` club results/fixtures\n"
    "`/context on|off|status` day-context remarks\n"
    "`/speak on|off|voice` spoken replies: always, never, or only after voice messages (if TTS is on)\n"
    "`/files [query] [category:<name>]` library files (send / open)\n"
    "`/doctor` self-check · `/errors [hours]` recent errors, grouped\n"
    "`/location [status|pause [hours]|resume|where]` phone location\n"
    "`/phone setup` Android checklist (Tailscale, OwnTracks)\n"
    "`/light [on|off|50%|color|scene] [room]` Hue lights (if enabled; also `/licht`)\n"
    "`/shop [add 2 l Milch, Eier|done <name>]` shopping list · `/stock [location|query]` · `/cook` "
    "what to cook (if kitchen enabled)\n"
    "`/app pair|devices|revoke <name>` companion app devices (if enabled)\n"
    "`/tell [name text]` message another Jarvis · `/todo-for <name> <text>` add to their todos "
    "(if the messages share point is on)\n"
    "`/help` this list"
)


async def _notify_sent(cb: CardSent, ids: list[str] | None, card: Card | None) -> None:
    try:
        await cb(ids, card)
    except Exception:
        log.exception("card-sent callback failed")


class Router:
    def __init__(
        self,
        agent: AgentRunner,
        channels: dict[str, Channel],
        allowed_users: dict[str, set[str]],
        bridge: ChatBridge | None = None,
        todo_store: TodoStore | None = None,
        routines: RoutineService | None = None,
        credits: CreditService | None = None,
        portfolio: PortfolioService | None = None,
        calendar: GoogleCalendarClient | None = None,
        context: ContextService | None = None,
        media: MediaProcessor | None = None,
        football: FootballService | None = None,
        *,
        speaker: TtsService | None = None,
        stream_replies: bool = False,
    ) -> None:
        self.speaker = speaker
        self._voiced: set[str] = set()
        """Conversations with a voice message waiting for its reply."""
        self._speech: set[asyncio.Task] = set()
        self.stream_replies = stream_replies
        self.football = football
        self.media = media
        self.context = context
        self.calendar = calendar
        self.portfolio = portfolio
        self.credits = credits
        self.routines = routines
        self.todo_store = todo_store
        self.bridge = bridge
        self.agent = agent
        self.channels = channels
        self.allowed_users = allowed_users
        self._locks: defaultdict[str, asyncio.Lock] = defaultdict(asyncio.Lock)
        self._busy: set[str] = set()
        self.incoming_hooks: list[Callable[[IncomingMessage], Awaitable[None]]] = []
        """Called for every allowed incoming message before routing (e.g. messages: mark read)."""
        self.reply_hooks: list[Callable[[str, str, str, list[str], bool], Awaitable[None]]] = []
        """Called after a model reply was posted: (channel, chat_id, text, message_ids, user_turn)."""
        self._pending: defaultdict[
            str, list[tuple[str, dict[str, ActionCallback], bool, list[dict], Card | None, CardSent | None]]
        ] = defaultdict(list)
        self.commands: dict[str, CommandHandler] = {
            "new": self._cmd_new,
            "reset": self._cmd_new,
            "model": self._cmd_model,
            "status": self._cmd_status,
            "help": self._cmd_help,
        }
        if todo_store is not None:
            self.commands["todos"] = self._cmd_todos
            self.commands["done"] = self._cmd_done
        if routines is not None:
            self.commands["routines"] = self._cmd_routines
            self.commands["routine"] = self._cmd_routine
        if credits is not None:
            self.commands["credits"] = self._cmd_credits
        if portfolio is not None:
            self.commands["portfolio"] = self._cmd_portfolio
        if football is not None:
            self.commands["football"] = self._cmd_football
        if calendar is not None:
            self.commands["calendar"] = self._cmd_calendar
        if context is not None:
            self.commands["context"] = self._cmd_context
        if speaker is not None:
            self.commands["speak"] = self._cmd_speak
        if bridge is not None:
            self.commands["tasks"] = self._cmd_tasks
            self.commands["cancel"] = self._cmd_cancel
            self.commands["rules"] = self._cmd_rules

    def is_allowed(self, msg: IncomingMessage) -> bool:
        return msg.user_id in self.allowed_users.get(msg.channel, set())

    async def handle(self, msg: IncomingMessage) -> None:
        if not self.is_allowed(msg):
            log.info("ignored message from non-allowed user %s on %s", msg.user_id, msg.channel)
            return
        for hook in self.incoming_hooks:
            try:
                await hook(msg)
            except Exception:
                log.exception("incoming hook failed")
        if self.media and msg.attachments:
            msg = await self._transcribe_voice(msg)
            if msg is None:
                return
            if msg.voice:
                self._voiced.add(msg.session_key)

        text = msg.text.strip()
        name, _, arg = text[1:].partition(" ") if text.startswith("/") else ("", "", "")
        is_task_cmd = name.lower() in ("tasks", "cancel", "rules")
        if self.bridge and not is_task_cmd and await self.bridge.try_route(msg):
            return
        if text.startswith("/"):
            handler = self.commands.get(name.lower())
            if handler:
                if reply := await handler(msg, arg.strip()):  # "" = the handler posted its own reply
                    await self._reply(msg, reply)
                return

        images: list[dict] = []
        if msg.attachments and self.media:
            async with self.channels[msg.channel].typing(msg.chat_id):
                files = await self.media.files(msg.attachments, msg.message_id)
            for notice in files.notices:
                await self._reply(msg, notice)
            images = files.images
            if not images and not files.text and not text:
                return
            text = "\n\n".join(
                t for t in (text or "(No message text; see the attachments.)", files.text) if t
            )
        elif msg.attachments and not text:
            await self._reply(msg, "I can't read attachments yet, only text.")
            return
        elif msg.attachments:
            names = ", ".join(a.filename for a in msg.attachments)
            text += f"\n\n(The user also attached files you can't see yet: {names})"
        if not text:
            return

        await self._turns(
            msg.session_key,
            msg.channel,
            msg.chat_id,
            text,
            msg.message_id,
            user=True,
            is_dm=msg.is_dm,
            images=images,
        )

    async def _transcribe_voice(self, msg: IncomingMessage) -> IncomingMessage | None:
        """Transcribe voice memos, echo each transcript, and return the message with the transcript as its
        text (audio attachments removed); None when nothing is left to handle."""
        assert self.media
        async with self.channels[msg.channel].typing(msg.chat_id):
            voice = await self.media.transcribe(msg.attachments)
        for t in voice.transcripts:
            await self._reply(msg, f'🎙️ "{t}"')
        for err in voice.errors:
            await self._reply(msg, err)
        text = "\n\n".join(t for t in (msg.text.strip(), *voice.transcripts) if t)
        if not text and not voice.rest:
            return None
        return replace(msg, text=text, attachments=voice.rest, voice=bool(voice.transcripts))

    async def system_turn(
        self,
        channel: str,
        chat_id: str,
        note: str,
        actions: dict[str, ActionCallback] | None = None,
        card: Card | None = None,
        on_sent: CardSent | None = None,
    ) -> None:
        """Run a master-agent turn for a system note (e.g. a finished task) in that chat's session.

        Queued behind a running turn like a user message; `actions` become buttons on the reply; with
        `card` the reply is shown as its subtitle (unless the turn was batched with other notes).
        `on_sent(ids, card)` reports the posted card, or `(None, None)` when it was not shown."""
        if channel not in self.channels:
            raise KeyError(channel)
        session_key = getattr(self.channels[channel], "session_key", None)  # channel-defined conversation
        key = session_key(chat_id) if callable(session_key) else f"{channel}:{chat_id}"
        await self._turns(key, channel, chat_id, note, None, actions, card=card, on_sent=on_sent)

    async def _turns(
        self,
        key: str,
        channel_name: str,
        chat_id: str,
        text: str,
        reply_to: str | None,
        actions: dict[str, ActionCallback] | None = None,
        *,
        user: bool = False,
        is_dm: bool = False,
        images: list[dict] | None = None,
        card: Card | None = None,
        on_sent: CardSent | None = None,
    ) -> None:
        """user: the text is the user's own message (enables day context); False for system notes.
        images: image content blocks sent along with the text."""
        if key in self._busy:
            # batched into the next turn, no reply now
            self._pending[key].append((text, actions or {}, user, images or [], card, on_sent))
            return
        self._busy.add(key)
        try:
            async with self._locks[key]:
                channel = self.channels[channel_name]
                batch = [(text, actions or {}, user, images or [], card, on_sent)]
                while batch:
                    prompt = "\n\n".join(t for t, *_ in batch)
                    acts = {k: v for _, a, *_ in batch for k, v in a.items()}
                    user_turn = any(u for _, _, u, *_ in batch)
                    imgs = [b for _, _, _, i, *_ in batch for b in i]
                    one_card = batch[0][4] if len(batch) == 1 else None
                    extra: dict = {"images": imgs} if imgs else {}
                    speak = user_turn and self.speaker is not None and key in self._voiced
                    self._voiced.discard(key)
                    writer = None
                    plain = not acts and not one_card
                    if self.stream_replies and user_turn and plain and can_stream(channel):
                        writer = StreamWriter(channel, chat_id, reply_to)
                        extra["on_text"] = writer.update
                    async with channel.typing(chat_id):
                        if self.agent.needs_daily_reset(key, datetime.now().astimezone()):
                            await self.agent.summarize_and_reset(key)
                        reply = await self.agent.run(key, prompt, user_turn=user_turn, is_dm=is_dm, **extra)
                    if writer is None or not await writer.finish(reply.text):
                        out_card = replace(one_card, subtitle=reply.text) if one_card and reply.text else None
                        ids = await send_with_actions(
                            channel, chat_id, reply.text, acts, reply_to, card=out_card
                        )
                    else:
                        ids, out_card = writer.message_ids, None
                    if user_turn and self.speaker is not None:
                        self._speak_later(
                            channel, chat_id, f"{channel_name}:{chat_id}", reply.text, ids, speak
                        )
                    for hook in self.reply_hooks:
                        try:
                            await hook(channel_name, chat_id, reply.text, ids, user_turn)
                        except Exception:
                            log.exception("reply hook failed")
                    for *_, sent_cb in batch:
                        if sent_cb is not None:
                            await _notify_sent(sent_cb, ids if out_card else None, out_card)
                    batch = self._pending.pop(key, [])
        finally:
            self._busy.discard(key)
            self._pending.pop(key, None)

    def _speak_later(
        self, channel: Channel, chat_id: str, chat: str, text: str, ids: list[str], voiced: bool
    ) -> None:
        """Synthesize the reply in the background and attach it to the posted message (app channel)."""
        attach = getattr(channel, "attach_audio", None)
        if attach is None or not ids or not text.strip() or not self.speaker.should_speak(chat, voiced):
            return

        async def run() -> None:
            try:
                path = await self.speaker.speak(text)
                if path is not None:
                    await attach(chat_id, ids[0], path)
            except Exception as e:
                log.warning("spoken reply failed: %s", e)

        task = asyncio.create_task(run())
        self._speech.add(task)
        task.add_done_callback(self._speech.discard)

    async def drain_speech(self) -> None:
        """Wait for pending spoken replies (tests, shutdown)."""
        if self._speech:
            await asyncio.gather(*list(self._speech), return_exceptions=True)

    async def _cmd_speak(self, msg: IncomingMessage, arg: str) -> str:
        assert self.speaker
        chat = f"{msg.channel}:{msg.chat_id}"
        mode = arg.strip().lower()
        if mode in ("on", "off", "voice"):
            self.speaker.set_mode(chat, mode)
            return {
                "on": "I'll read every reply aloud (in the app).",
                "off": "Spoken replies are off.",
                "voice": "I'll speak my reply when you talk to me by voice.",
            }[mode]
        if mode in ("", "status"):
            return f"Spoken replies: {self.speaker.mode(chat)}. Usage: /speak on|off|voice"
        return "Usage: /speak on|off|voice"

    async def _reply(self, msg: IncomingMessage, text: str) -> None:
        await self.channels[msg.channel].send(
            OutgoingMessage(chat_id=msg.chat_id, text=text, reply_to=msg.message_id)
        )

    async def _cmd_new(self, msg: IncomingMessage, arg: str) -> str:
        async with self._locks[msg.session_key]:  # wait for a running turn
            summary = await self.agent.summarize_and_reset(msg.session_key)
        return "Saved a summary to today's notes. Fresh start." if summary else "Fresh start."

    async def _cmd_model(self, msg: IncomingMessage, arg: str) -> str:
        if not arg:
            aliases = ", ".join(f"{a} ({m})" for a, m in self.agent.model_aliases().items())
            return f"Current model: {self.agent.current_model(msg.session_key)}\nAliases: {aliases}, default"
        try:
            model = self.agent.set_model(msg.session_key, arg)
        except ValueError as e:
            return str(e)
        return f"Model set to {model}."

    async def _cmd_status(self, msg: IncomingMessage, arg: str) -> str:
        return self.agent.status(msg.session_key)

    async def _cmd_help(self, msg: IncomingMessage, arg: str) -> str:
        return HELP

    async def _cmd_todos(self, msg: IncomingMessage, arg: str) -> str:
        from ..todos.format import format_overview

        assert self.todo_store
        return format_overview(self.todo_store.list("open"), datetime.now())

    async def _cmd_done(self, msg: IncomingMessage, arg: str) -> str:
        assert self.todo_store
        if not arg.lstrip("#").isdigit():
            return "Usage: /done <id>"
        todo = self.todo_store.update(int(arg.lstrip("#")), status="done")
        return f"Done: {todo.text}" if todo else "No such todo."

    async def _cmd_tasks(self, msg: IncomingMessage, arg: str) -> str:
        from ..delegation.bridge import format_jobs

        assert self.bridge and self.bridge.manager
        store = self.bridge.manager.store
        active = store.list(active_only=True)
        ids = {j.id for j in active}
        return format_jobs(active + [j for j in store.list(limit=5) if j.id not in ids])

    async def _cmd_cancel(self, msg: IncomingMessage, arg: str) -> str:
        assert self.bridge and self.bridge.manager
        if not arg:
            return "Usage: /cancel <id>"
        return "Cancelled." if await self.bridge.manager.cancel(arg) else "No such active task."

    async def _cmd_rules(self, msg: IncomingMessage, arg: str) -> str:
        from ..delegation.registry import format_rules

        assert self.bridge and self.bridge.manager
        m = self.bridge.manager
        return format_rules(m.registry, m.default_action)

    async def _cmd_routines(self, msg: IncomingMessage, arg: str) -> str:
        assert self.routines
        return self.routines.overview()

    async def _cmd_routine(self, msg: IncomingMessage, arg: str) -> str:
        assert self.routines
        verb, _, name = arg.partition(" ")
        if verb.lower() != "run" or not name.strip():
            return "Usage: /routine run <id|briefing|evening|weekly|memory_upkeep|mailreview>"
        return await self.routines.run_now(name)

    async def _cmd_credits(self, msg: IncomingMessage, arg: str) -> str:
        from ..usage.credits import format_summary, money, parse_amount

        assert self.credits
        svc = self.credits
        verb, _, rest = arg.partition(" ")
        verb = verb.lower()
        if verb in ("add", "set"):
            amount_text, _, note = rest.strip().partition(" ")
            amount = parse_amount(amount_text)
            if amount is None or (verb == "add" and amount == 0):
                return f"Usage: /credits {verb} <amount> [note]"
            if verb == "add":
                svc.store.add_topup(amount, note.strip())
                reply = f"Top-up of {money(amount, svc.currency)} recorded."
            else:
                svc.store.add_calibration(amount, note.strip())
                reply = f"Calibrated: {money(amount, svc.currency)} remaining right now."
            svc.invalidate()
            return reply
        if verb == "undo":
            row = svc.store.undo_topup()
            svc.invalidate()
            return f"Removed top-up of {money(row['amount_usd'], svc.currency)}." if row else "No top-ups."
        if arg:
            return "Usage: /credits [add <amount> [note] | set <remaining> [note] | undo]"
        return format_summary(await svc.aestimate(fresh=True), datetime.now().astimezone().tzinfo)

    async def _cmd_football(self, msg: IncomingMessage, arg: str) -> str:
        assert self.football
        lines = await self.football.lines()
        return "\n".join(lines) if lines else "No recent or upcoming matches found."

    async def _cmd_portfolio(self, msg: IncomingMessage, arg: str) -> str:
        from ..portfolio.format import table

        assert self.portfolio
        usage = "Usage: /portfolio [set|buy|sell <symbol|ISIN> <qty> <price> | remove <symbol>]"
        parts = arg.split()
        if not parts:
            return table(await self.portfolio.snapshot())
        verb = parts[0].lower()
        if verb == "remove" and len(parts) == 2:
            return await self.portfolio.apply("remove", parts[1])
        if verb in ("set", "buy", "sell") and len(parts) == 4:
            return await self.portfolio.apply(verb, parts[1], parts[2], parts[3])
        return usage

    async def _cmd_context(self, msg: IncomingMessage, arg: str) -> str:
        assert self.context
        verb = arg.lower()
        if verb in ("on", "off"):
            self.context.set_enabled(verb == "on")
            return "Day context on (mutes cleared)." if verb == "on" else "Day context off."
        if verb in ("", "status"):
            return self.context.status(datetime.now().astimezone())
        return "Usage: /context on|off|status"

    async def _cmd_calendar(self, msg: IncomingMessage, arg: str) -> str:
        from datetime import timedelta

        from ..calendar_g.format import agenda

        assert self.calendar
        span = {"": (0, 1), "today": (0, 1), "tomorrow": (1, 1), "week": (0, 7)}.get(arg.lower())
        if span is None:
            return "Usage: /calendar [today|tomorrow|week]"
        today = self.calendar.today()
        first, days = today + timedelta(days=span[0]), span[1]
        start = datetime(first.year, first.month, first.day, tzinfo=self.calendar.tz)
        try:
            events = await self.calendar.events(start, start + timedelta(days=days))
        except Exception as e:
            log.warning("calendar command failed: %s", e)
            return f"Calendar unavailable: {e}"
        return agenda(events, first, first + timedelta(days=days - 1))
