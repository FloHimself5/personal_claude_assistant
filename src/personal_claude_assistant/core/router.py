"""Routes incoming messages: allowlist → commands → master agent, one turn at a time per chat."""

from __future__ import annotations

import asyncio
import logging
from collections import defaultdict
from collections.abc import Awaitable, Callable
from dataclasses import replace
from datetime import datetime
from typing import TYPE_CHECKING

from .actions import durable, register_action
from .agent import AgentRunner
from .interfaces import (
    ActionCallback,
    Card,
    CardSent,
    Channel,
    CommandHandler,
    IncomingMessage,
    OutgoingMessage,
    admin_only,
    is_admin_only,
    send_with_actions,
)
from .kiosk import is_kiosk_session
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
    from ..usage.credits import CreditService

log = logging.getLogger(__name__)

HELP = (
    "Commands:\n`/new` summarize to notes, then start fresh\n`/model [alias|default]` show or switch model\n"
    "`/status` model, session, tokens, cost\n`/status all [group]` what is on/off\n"
    "`/todos` open todos\n`/done <id>` complete a todo\n"
    "`/tasks` list delegated tasks · `/rules` tool rules\nReply to a [task] message to answer or follow up.\n"
    "`/cancel <id>` cancel a task\n`/routines` scheduled messages · `/routine run <id|name>`\n"
    "`/brief tomorrow <text>` · `/brief less|notable|off|on <section>` briefing prefs\n"
    "`/credits [add <amt> [note]|set <remaining> [note]|undo]` extra-usage credits\n"
    "`/portfolio [set|buy|sell <sym|ISIN> <qty> <price> | remove <sym>]` holdings, P/L\n"
    "`/calendar [today|tomorrow|week]` agenda · `/football` club results/fixtures\n"
    "`/context on|off|status` day-context remarks\n"
    "`/files [query] [category:<name>]` library files (send / open) · `/vault` encrypted vault status\n"
    "`/doctor` self-check · `/errors [hours]` recent errors, grouped · `/tools stats` tool-search use\n"
    "`/location [status|pause [hours]|resume|where]` phone location\n"
    "`/phone setup` Android checklist (Tailscale, OwnTracks)\n"
    "`/light [on|off|50%|color|scene] [room]` Hue lights (if enabled; also `/licht`)\n"
    "`/shop [add 2 l Milch, Eier|done <name>]` shopping list · `/stock [location|query]` · `/cook` "
    "what to cook (if kitchen enabled)\n"
    "`/app pair|devices|revoke <name>` companion app devices (if enabled)\n"
    "`/tell [name text]` message another Jarvis · `/todo-for <name> <text>` add to their todos "
    "(if the messages share point is on)\n"
    "`/fast` ⚡ instant local phrases: lights, shopping list, timers, reminders, stock (no model run)\n"
    "`/help` this list"
)


ADMIN_COMMANDS = frozenset({"errors", "credits", "rules", "instances", "restart"})
"""Built-in admin-only commands; feature commands use ``interfaces.admin_only``. On a user instance they
are hidden from /help and the slash list and refused (with an offer to tell the admin)."""
YES = frozenset({"yes", "y", "ja", "yes please", "ok", "please", "👍"})
TELL_BUTTON = "Yes, tell them"


def admin_arg_only(name: str, arg: str) -> bool:
    """Admin-only uses of an otherwise shared command: ``/app pair <other instance>``."""
    verb, _, rest = arg.strip().partition(" ")
    verb = verb.lower()
    return name == "app" and (verb == "release" or (verb == "pair" and bool(rest.strip())))


def help_text(hidden: set[str]) -> str:
    """HELP without the parts (``·``-separated) that start with a hidden command."""
    out = []
    for line in HELP.splitlines():
        parts = [p for p in line.split(" · ") if p.split(" ")[0].strip("`/").split("[")[0] not in hidden]
        if parts:
            out.append(" · ".join(parts))
    return "\n".join(out)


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
        stream_replies: bool = False,
    ) -> None:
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
        self.role = "admin"
        """``user``: admin-only commands are hidden and refused (set by the wiring from instance.role)."""
        self.admin_name = ""
        self.user_models: list[str] | None = None
        """On a user instance: the /model aliases allowed (None = all)."""
        self.tell_admin: Callable[[str], Awaitable[str]] | None = None
        """Send a /tell to the admin (messages share point); None: the refusal offers nothing."""
        self._offers: dict[str, str] = {}
        """session key -> refused command the user may ask the admin about (answer "yes")."""
        self._locks: defaultdict[str, asyncio.Lock] = defaultdict(asyncio.Lock)
        self._busy: set[str] = set()
        self.incoming_hooks: list[Callable[[IncomingMessage], Awaitable[None]]] = []
        """Called for every allowed incoming message before routing (e.g. messages: mark read)."""
        self.reply_hooks: list[Callable[[str, str, str, list[str], bool], Awaitable[None]]] = []
        """Called after a model reply was posted: (channel, chat_id, text, message_ids, user_turn)."""
        self.intercepts: list[Callable[[IncomingMessage], Awaitable[str | OutgoingMessage | None]]] = []
        """Tried in order for a plain-text message before the agent; the first non-None result answers it.
        A kiosk message only meets those marked `kiosk_safe` (see `handle`)."""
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
            register_action("todos.done", self._done_action)
            self.commands["todos"] = self._cmd_todos
            self.commands["done"] = self._cmd_done
        if routines is not None:
            self.commands["routines"] = self._cmd_routines
            self.commands["routine"] = self._cmd_routine
            self.commands["brief"] = self._cmd_brief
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
        if bridge is not None:
            self.commands["tasks"] = self._cmd_tasks
            self.commands["cancel"] = self._cmd_cancel
            self.commands["rules"] = self._cmd_rules
        if getattr(agent, "tool_watch", None) is not None:
            self.commands["tools"] = admin_only(self._cmd_tools)

    def is_allowed(self, msg: IncomingMessage) -> bool:
        return msg.user_id in self.allowed_users.get(msg.channel, set())

    # ---- roles -------------------------------------------------------------------------------

    @property
    def is_user(self) -> bool:
        return self.role == "user"

    def admin_command(self, name: str) -> bool:
        handler = self.commands.get(name)
        return name in ADMIN_COMMANDS or (handler is not None and is_admin_only(handler))

    def hidden_commands(self) -> set[str]:
        """Commands this instance hides (admin-only ones on a user instance)."""
        return {n for n in self.commands if self.admin_command(n)} if self.is_user else set()

    def visible_commands(self) -> dict[str, CommandHandler]:
        hidden = self.hidden_commands()
        return {n: h for n, h in self.commands.items() if n not in hidden}

    def _admin_label(self) -> str:
        return self.admin_name or "the admin"

    async def _refuse(self, msg: IncomingMessage, command: str) -> None:
        admin = self._admin_label()
        if self.tell_admin is None:
            await self._reply(msg, f"That one is for {admin}.")
            return
        self._offers[msg.session_key] = command
        key = msg.session_key

        async def tell() -> None:
            if self._offers.pop(key, None) is not None:
                await self._reply(msg, await self._forward(command))

        await send_with_actions(
            self.channels[msg.channel],
            msg.chat_id,
            f"That one is for {admin}. Want me to tell them?",
            {TELL_BUTTON: tell},
            msg.message_id,
        )

    async def _forward(self, command: str) -> str:
        assert self.tell_admin is not None
        try:
            return await self.tell_admin(f"Could you run `{command}` for me? I asked for it on my Jarvis.")
        except Exception as e:
            log.warning("could not tell the admin: %s", e)
            return f"Couldn't reach {self._admin_label()} right now."

    async def _answer_offer(self, msg: IncomingMessage) -> bool:
        """A "yes" to the last refusal forwards it to the admin; any other message drops the offer."""
        command = self._offers.pop(msg.session_key, None)
        if command is None:
            return False
        if msg.text.strip().lower().rstrip("!.") in YES:
            await self._reply(msg, await self._forward(command))
            return True
        return False

    async def handle(self, msg: IncomingMessage) -> None:
        if not self.is_allowed(msg):
            log.info("ignored message from non-allowed user %s on %s", msg.user_id, msg.channel)
            return
        if is_kiosk_session(msg.session_key):
            # shared display: plain text to its own restricted session; no slash commands, capture,
            # delegation, intercepts, attachments or incoming hooks (they act on the owner's data), except
            # the few whose function carries `kiosk_safe = True`
            if self.media and msg.attachments:  # a voice message: transcript only, the audio is dropped
                routed = await self._transcribe_voice(msg)
                if routed is None:
                    return
                msg = replace(routed, attachments=[])
                for hook in self.incoming_hooks:
                    if getattr(hook, "kiosk_safe", False):  # e.g. the spoken reply to a voice message
                        try:
                            await hook(msg)
                        except Exception:
                            log.exception("incoming hook failed")
            text = msg.text.strip()
            if text and not text.startswith("/") and await self._intercept(msg, kiosk=True):
                return
            if text:
                await self._turns(msg.session_key, msg.channel, msg.chat_id, text, msg.message_id, user=True)
            return
        routed: IncomingMessage | None = msg
        if self.media and msg.attachments:
            routed = await self._transcribe_voice(msg)  # hooks see the transcript (`voice` flag set)
        for hook in self.incoming_hooks:
            try:
                await hook(routed or msg)
            except Exception:
                log.exception("incoming hook failed")
        if routed is None:
            return
        msg = routed

        if self._offers and await self._answer_offer(msg):
            return
        text = msg.text.strip()
        name, _, arg = text[1:].partition(" ") if text.startswith("/") else ("", "", "")
        is_task_cmd = name.lower() in ("tasks", "cancel", "rules")
        if self.bridge and not is_task_cmd and await self.bridge.try_route(msg):
            return
        if text.startswith("/"):
            handler = self.commands.get(name.lower())
            if (
                handler
                and self.is_user
                and (self.admin_command(name.lower()) or admin_arg_only(name.lower(), arg))
            ):
                await self._refuse(msg, text)
                return
            if handler:
                if reply := await handler(msg, arg.strip()):  # "" = the handler posted its own reply
                    await self._reply(msg, reply)
                return
        if self.intercepts and text and not msg.attachments and not text.startswith("/"):
            if await self._intercept(msg):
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
        if msg.written is not None:
            text += (
                f"\n\n(Written {msg.written:%A %Y-%m-%d %H:%M} on a phone without a connection, delivered"
                ' only now. "Today", "tomorrow" and "in an hour" count from then.)'
            )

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

    async def _intercept(self, msg: IncomingMessage, *, kiosk: bool = False) -> bool:
        """True when an intercept answered `msg` (no agent turn; works while a turn is running).
        kiosk: deny by default, only intercepts marked `kiosk_safe` see the message."""
        for fn in self.intercepts:
            if kiosk and getattr(fn, "kiosk_safe", False) is not True:
                continue
            try:
                out = await fn(msg)
            except Exception:
                log.exception("intercept failed")
                continue
            if out is None:
                continue
            if out == "":
                return True
            if isinstance(out, str):
                out = OutgoingMessage(msg.chat_id, out, reply_to=msg.message_id)
            elif out.reply_to is None:
                out = replace(out, reply_to=msg.message_id)
            ids = await self.channels[msg.channel].send(out)
            for hook in self.reply_hooks:  # e.g. a spoken reply to a voice memo
                try:
                    await hook(msg.channel, msg.chat_id, out.text, list(ids or []), True)
                except Exception:
                    log.exception("reply hook failed")
            return True
        return False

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
        from ..media.processor import kind

        secs = sum(a.duration or 0.0 for a in msg.attachments if kind(a) == "audio")
        return replace(
            msg, text=text, attachments=voice.rest, voice=bool(voice.transcripts), voice_seconds=secs
        )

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
                    writer = None
                    plain = not acts and not one_card
                    if self.stream_replies and user_turn and plain and can_stream(channel):
                        writer = StreamWriter(channel, chat_id, reply_to)
                        extra["on_text"] = writer.update
                    async with channel.typing(chat_id):
                        if self.agent.needs_daily_reset(key, datetime.now().astimezone()):
                            try:
                                await self.agent.summarize_and_reset(key)
                            except Exception:
                                log.warning("daily summary failed for %s; session kept", key)
                        reply = await self.agent.run(key, prompt, user_turn=user_turn, is_dm=is_dm, **extra)
                    if writer is None or not await writer.finish(reply.text):
                        out_card = replace(one_card, subtitle=reply.text) if one_card and reply.text else None
                        ids = await send_with_actions(
                            channel, chat_id, reply.text, acts, reply_to, card=out_card
                        )
                    else:
                        ids, out_card = writer.message_ids, None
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

    async def _reply(self, msg: IncomingMessage, text: str) -> None:
        await self.channels[msg.channel].send(
            OutgoingMessage(chat_id=msg.chat_id, text=text, reply_to=msg.message_id)
        )

    async def _cmd_new(self, msg: IncomingMessage, arg: str) -> str:
        async with self._locks[msg.session_key]:  # wait for a running turn
            try:
                summary = await self.agent.summarize_and_reset(msg.session_key)
            except Exception:
                return "Couldn't write the summary (model unavailable?). Session kept; try /new again later."
        return "Saved a summary to today's notes. Fresh start." if summary else "Fresh start."

    async def _cmd_model(self, msg: IncomingMessage, arg: str) -> str:
        allowed = self.user_models if self.is_user else None
        aliases_ = self.agent.model_aliases()
        if allowed is not None:
            aliases_ = {a: m for a, m in aliases_.items() if a in allowed}
        if not arg:
            aliases = ", ".join(f"{a} ({m})" for a, m in aliases_.items())
            return f"Current model: {self.agent.current_model(msg.session_key)}\nAliases: {aliases}, default"
        if allowed is not None and arg.strip().lower() not in (*aliases_, "default"):
            options = ", ".join([*aliases_, "default"])
            return f"On this Jarvis you can pick: {options}. Ask {self._admin_label()} for other models."
        try:
            model = self.agent.set_model(msg.session_key, arg)
        except ValueError as e:
            return str(e)
        return f"Model set to {model}."

    async def _cmd_status(self, msg: IncomingMessage, arg: str) -> str:
        word, _, rest = arg.strip().partition(" ")
        if word.lower() in ("all", "alles") and (overview := self.commands.get("overview")) is not None:
            return await overview(msg, rest.strip())
        return self.agent.status(msg.session_key)

    async def _cmd_tools(self, msg: IncomingMessage, arg: str) -> str:
        if arg.strip().lower() not in ("", "stats"):
            return "Usage: /tools stats"
        return self.agent.tool_watch.stats()  # type: ignore[attr-defined]

    async def _cmd_help(self, msg: IncomingMessage, arg: str) -> str:
        return help_text(self.hidden_commands() | ADMIN_COMMANDS) if self.is_user else HELP

    async def _done_action(self, payload: dict) -> None:
        """Durable "Done" button of the /todos card (survives restarts)."""
        assert self.todo_store
        self.todo_store.update(int(payload["id"]), status="done")

    async def _cmd_todos(self, msg: IncomingMessage, arg: str) -> str:
        """`/todos`: compact focus card (top 3 + "and N more") with Done buttons; `/todos all`: full overview;
        `/todos <project>`: the card for one project."""
        from ..todos.format import format_card, format_overview

        assert self.todo_store
        now = datetime.now()
        if arg.strip().lower() == "all":
            return format_overview(self.todo_store.list("open"), now)
        text, top = format_card(self.todo_store.list("open", project=arg.strip() or None), now)
        if not top:
            return text
        channel = self.channels[msg.channel]
        if getattr(channel, "name", "") == "app":  # the app renders a compact list card (Done = its outbox)
            from ..todos.format import list_card

            card = list_card(self.todo_store.list("open", project=arg.strip() or None), now)
            await send_with_actions(channel, msg.chat_id, text, None, msg.message_id, card=card)
            return ""
        actions = {f"Done #{t.id}": durable("todos.done", {"id": t.id}) for t in top}
        await send_with_actions(channel, msg.chat_id, text, actions, msg.message_id)
        return ""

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

    async def _cmd_brief(self, msg: IncomingMessage, arg: str) -> str:
        assert self.routines
        return self.routines.brief_command(arg)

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
