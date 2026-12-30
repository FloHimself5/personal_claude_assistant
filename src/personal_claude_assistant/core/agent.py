"""The master agent: one Claude Agent SDK conversation per chat."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections import Counter
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol

from claude_agent_sdk import (
    AssistantMessage,
    ClaudeAgentOptions,
    ClaudeSDKClient,
    HookMatcher,
    RateLimitEvent,
    ResultMessage,
    StreamEvent,
    TextBlock,
    ToolUseBlock,
)

from ..config import AgentConfig
from ..routines.store import RoutineStore
from ..routines.tools import create_routine_server
from ..todos.store import TodoStore
from ..tools.memory import append_daily_summary, create_memory_server
from ..tools.todos import create_todo_server
from ..tools.web import create_web_server
from ..usage.credits import CreditStore, record_credit_state
from ..usage.events import UsageStore
from ..usage.plan import RateLimitStore
from ..util.child_env import withheld_env
from .guard import FILE_TOOLS, FILE_TOOLS_MATCHER, make_workspace_guard
from .kiosk import filter_kiosk_tools, is_kiosk_session, kiosk_prompt, make_kiosk_guard
from .limits import WAITING_TEXT, DailyBudget, RunSlots, retry_delay, run_slot
from .models import Answered, resolve_model, same_model
from .prompt import MINIMAL_PROMPT, build_memory_context, build_system_prompt, prompt_change_note
from .sessions import SessionStore
from .tool_search import (
    DEFAULT_CORE_TOOLS,
    TOOL_SEARCH,
    TOOL_SEARCH_PROMPT,
    mark_always_load,
    search_env,
)
from .tool_watch import ToolWatch

log = logging.getLogger(__name__)


TextCallback = Callable[[str], Awaitable[None]]
"""Receives the visible reply text written so far (text deltas of the current assistant message)."""


@dataclass
class AgentReply:
    text: str
    session_id: str | None = None
    cost_usd: float | None = None
    is_error: bool = False


@dataclass
class ProbeResult:
    """What `MasterAgent.probe` saw besides the tool calls."""

    text: str = ""
    model: str | None = None
    """The model that answered."""
    cost_usd: float = 0.0
    error: str = ""


class AgentRunner(Protocol):
    async def run(
        self,
        session_key: str,
        prompt: str,
        *,
        user_turn: bool = False,
        is_dm: bool = False,
        images: list[dict[str, Any]] | None = None,
        on_text: TextCallback | None = None,
    ) -> AgentReply: ...
    def reset(self, session_key: str) -> None: ...
    def status(self, session_key: str) -> str: ...
    async def summarize_and_reset(self, session_key: str) -> str | None: ...
    def needs_daily_reset(self, session_key: str, now: datetime) -> bool: ...
    def current_model(self, session_key: str) -> str: ...
    def model_aliases(self) -> dict[str, str]: ...
    def set_model(self, session_key: str, alias: str) -> str: ...


class ContextProvider(Protocol):
    """Optional per-turn day context, e.g. `[context: short_night 5h10]`; None = nothing to add.

    May also offer `glance(chat_key, now, *, is_dm)` -> `[glance: …]` (todos, next events), used when
    `agent.glance` is on."""

    def line(self, chat_key: str, now: datetime, *, is_dm: bool = False) -> Awaitable[str | None]: ...


CONTEXT_TIMEOUT = 3.0
"""Hard cap; the provider itself answers within ~1.5 s (stale cache or nothing)."""


def _ms(since: float) -> int:
    return round((time.perf_counter() - since) * 1000)


def session_gone(exc: BaseException | None) -> bool:
    """True when the Claude CLI could not resume a stored session ("No conversation found ...")."""
    seen: set[int] = set()
    while exc is not None and id(exc) not in seen:
        seen.add(id(exc))
        if "no conversation found" in str(exc).lower():
            return True
        exc = exc.__cause__ or exc.__context__
    return False


def _tool_summary(tools: Counter[str]) -> str:
    return ",".join(f"{n}:{c}" if c > 1 else n for n, c in tools.most_common()) or "-"


def user_content(text: str, images: list[dict[str, Any]] | None) -> str | list[dict[str, Any]]:
    """Message content: plain text, or image blocks followed by a text block."""
    if not images:
        return text
    return [*images, {"type": "text", "text": text}]


async def _stream_one(content: list[dict[str, Any]]) -> AsyncIterator[dict[str, Any]]:
    yield {"type": "user", "message": {"role": "user", "content": content}, "parent_tool_use_id": None}


SUMMARY_PROMPT = (
    "Summarize this conversation for your daily notes: at most 5 short bullets (facts learned about "
    "the user, decisions, open follow-ups). Output only the bullets; output NONE if nothing is worth keeping."
)


class SummaryError(RuntimeError):
    """The conversation summary failed; the session was kept so nothing is lost."""


class MasterAgent:
    """Runs the master agent. Sessions are persisted in a SessionStore (SQLite)."""

    def __init__(
        self,
        cfg: AgentConfig,
        store: SessionStore,
        prompt_fragments: list[str] | None = None,
        turn_servers: Callable[[str], tuple[dict[str, Any], list[str]]] | None = None,
        todo_store: TodoStore | None = None,
        usage_store: UsageStore | None = None,
        rate_limit_store: RateLimitStore | None = None,
        routine_store: RoutineStore | None = None,
        credit_store: CreditStore | None = None,
        extra_servers: dict[str, tuple[Any, list[str]]] | None = None,
        context_provider: ContextProvider | None = None,
        memory_tools: list[Any] | None = None,
        run_slots: RunSlots | None = None,
        budget: DailyBudget | None = None,
        tool_watch: ToolWatch | None = None,
    ) -> None:
        """extra_servers: name -> (in-process MCP server, allowed tool names), always attached.
        context_provider: adds a day-context line to user turns (never to the system prompt).
        memory_tools: extra SdkMcpTools on the memory server (e.g. context_mute).
        run_slots: cross-process cap on simultaneous Claude runs (None: no cap).
        budget: daily soft cap; once reached, user turns get a short notice (once per chat and day).
        tool_watch: ToolSearch / "can't" counters for `/tools stats` (default: in memory)."""
        self.tool_watch = tool_watch if tool_watch is not None else ToolWatch()
        self.cfg = cfg
        self.run_slots = run_slots
        self.budget = budget
        self.on_budget_reached: Callable[[float, float], Awaitable[None]] | None = None
        """(spent, cap) once per day when the cap is reached (a user instance: a short note to the admin)."""
        self.context_provider = context_provider
        self.driving: Any = None
        """core/driving.DrivingState: while on, a short hint rides in the user turn."""
        self.credit_store = credit_store
        self.rate_limit_store = rate_limit_store
        self.usage_store = usage_store
        self.store = store
        self.prompt_fragments = prompt_fragments or []
        self._summary_retry_at: dict[str, datetime] = {}
        self.turn_servers = turn_servers  # session_key -> (extra MCP servers, allowed tool names)
        self.kiosk_servers: dict[str, Any] = {}
        """MCP servers that replace the normal one of the same name on a shared display (same tool names)."""
        self.kiosk_only = False
        """The household's instance: every session is a shared display's, whatever its key."""
        cfg.workspace.mkdir(parents=True, exist_ok=True)
        self._memory_server, self._memory_tools = create_memory_server(cfg.workspace, memory_tools)
        self._servers: dict = {"memory": self._memory_server}
        self._server_tools = list(self._memory_tools)
        if todo_store is not None:
            todo_server, todo_tools = create_todo_server(todo_store)
            self._servers["todos"] = todo_server
            self._server_tools += todo_tools
        if routine_store is not None:
            routine_server, routine_tools = create_routine_server(routine_store)
            self._servers["routines"] = routine_server
            self._server_tools += routine_tools
        if cfg.web.enabled:
            web_server, web_tools = create_web_server(cfg.web)
            self._servers["web"] = web_server
            self._server_tools += web_tools
        for name, (server, names) in (extra_servers or {}).items():
            self._servers[name] = server
            self._server_tools += names

    @property
    def core_tools(self) -> set[str]:
        """Tool names always loaded when tool search is on (config `agent.core_tools` or the default set)."""
        names = self.cfg.core_tools if self.cfg.core_tools is not None else DEFAULT_CORE_TOOLS
        return set(names)

    def _record_rate_limit(self, msg: RateLimitEvent) -> None:
        if self.rate_limit_store is not None:
            try:
                self.rate_limit_store.record(msg.rate_limit_info)
            except Exception:
                log.exception("could not record rate limit")
        record_credit_state(self.credit_store, msg)

    def _record_usage(
        self,
        source: str,
        session_key: str,
        result: ResultMessage,
        cost: float | None = None,
        model: str | None = None,
        answered: str | None = None,
        **timing: int | None,
    ) -> None:
        """model: the configured one; answered: the one that really answered.
        timing: optional total_ms / tool_calls for the usage row."""
        if self.usage_store is None:
            return
        try:
            self.usage_store.record(
                source,
                session_key,
                model or self._model(session_key),
                result.usage,
                result.total_cost_usd if cost is None else cost,
                answered=answered,
                **timing,
            )
        except Exception:
            log.exception("could not record usage")

    def _model(self, key: str) -> str | None:
        return self.resolve_model(self.store.get_model(key) or self.cfg.model)

    def resolve_model(self, name: str | None) -> str | None:
        """Full ID of a model name (`agent.models`, then the defaults); every run goes through this."""
        return resolve_model(name, self.cfg.models)

    def _summary_model(self, key: str) -> str | None:
        """Model for summary calls (cheaper than the session's); falls back to the session model."""
        name = (self.cfg.summary_model or "").strip()
        return self.resolve_model(name) if name else self._model(key)

    def _build_prompt(self, now: datetime, *, with_memory: bool = False, tool_notes: bool = True) -> str:
        """The static system prompt (cacheable); MEMORY.md and notes only when `with_memory`. Without
        `tool_notes` the feature fragments are left out (they describe tools, useless in a tool-less call)."""
        fragments: list[str] = []
        if tool_notes:
            fragments = self.prompt_fragments + (
                [TOOL_SEARCH_PROMPT] if self.cfg.tool_search != "off" else []
            )
        return build_system_prompt(
            self.cfg.workspace,
            self.cfg.prompt_files,
            fragments,
            today=now.date(),
            recent_days=self.cfg.recent_notes_days,
            with_memory=with_memory,
        )

    def _memory_block(self, now: datetime) -> str:
        """Profile, open items and recent notes for a fresh session's first turn (user turn, not system)."""
        ctx = build_memory_context(
            self.cfg.workspace, self.cfg.prompt_files, now.date(), self.cfg.recent_notes_days
        )
        return f"<memory_context>\n{ctx}\n</memory_context>\n" if ctx else ""

    def reset_reason(self, session_key: str, now: datetime) -> str | None:
        """Why this chat session should be summarized and restarted before the next message."""
        info = self.store.get(session_key)
        if info is None:
            return None
        cap, idle = self.cfg.max_turns_per_session, self.cfg.idle_reset_minutes
        if cap > 0 and info.turns >= cap:
            return f"{info.turns} turns (max {cap})"
        if idle > 0 and info.updated_at:
            last = datetime.fromisoformat(info.updated_at)
            if last.tzinfo is None:
                last = last.replace(tzinfo=UTC)
            if now - last > timedelta(minutes=idle):
                return f"idle {round((now - last).total_seconds() / 60)} min (max {idle})"
        return None

    async def _auto_reset(self, session_key: str) -> None:
        now = datetime.now().astimezone()
        reason = self.reset_reason(session_key, now)
        retry_at = self._summary_retry_at.get(session_key)
        if reason is None or (retry_at is not None and now < retry_at):
            return
        log.info("fresh session for %s: %s", session_key, reason)
        try:
            await self.summarize_and_reset(session_key)
        except SummaryError:
            pass  # session kept; summarize_and_reset scheduled the retry

    def _options(
        self,
        resume: str | None,
        system_prompt: str,
        model: str | None,
        *,
        summary: bool = False,
        session_key: str | None = None,
    ) -> ClaudeAgentOptions:
        kiosk = self.kiosk_only or is_kiosk_session(session_key)
        builtin = [] if summary or kiosk else list(self.cfg.builtin_tools)  # kiosk: no bash/web/files
        servers = self._servers
        tools = self._server_tools
        if self.turn_servers and session_key and not summary:
            extra, extra_tools = self.turn_servers(session_key)
            servers, tools = {**servers, **extra}, tools + extra_tools
        if kiosk and not summary:
            servers, tools = filter_kiosk_tools({**servers, **self.kiosk_servers}, tools)  # deny by default
        if self.cfg.tool_search != "off" and not kiosk:
            # also on summary calls (nothing allowed there): a resumed history may hold tool references
            builtin = [*builtin, TOOL_SEARCH] if TOOL_SEARCH not in builtin else builtin
            if not summary:
                core = self.core_tools
                for server in servers.values():
                    mark_always_load(server, core)
        allowed = [] if summary else builtin + tools
        guard = {}
        if kiosk and not summary:
            guard = {"PreToolUse": [HookMatcher(matcher=None, hooks=[make_kiosk_guard(allowed)])]}
        elif not summary and any(t in FILE_TOOLS for t in builtin):
            guard = {
                "PreToolUse": [
                    HookMatcher(
                        matcher=FILE_TOOLS_MATCHER,
                        hooks=[make_workspace_guard(self.cfg.workspace, self.cfg.extra_paths)],
                    )
                ]
            }
        return ClaudeAgentOptions(
            system_prompt=system_prompt,
            cwd=str(self.cfg.workspace),
            tools=builtin,
            allowed_tools=allowed,
            mcp_servers={} if summary else servers,
            strict_mcp_config=True,
            skills=[],
            permission_mode="dontAsk",  # anything not explicitly allowed is denied, never prompts
            setting_sources=[],  # isolate from ~/.claude and project settings; we build the prompt
            model=self.resolve_model(model),
            max_turns=1 if summary else self.cfg.max_turns,
            max_budget_usd=self.cfg.max_budget_usd_per_message,
            resume=resume,
            hooks=guard or None,
            max_buffer_size=int(self.cfg.max_buffer_mb * 1024 * 1024),
            stderr=lambda line: log.debug("claude: %s", line),
            env={**withheld_env(), **search_env(self.cfg.tool_search)},
        )

    async def run(
        self,
        session_key: str,
        prompt: str,
        *,
        user_turn: bool = False,
        is_dm: bool = False,
        images: list[dict[str, Any]] | None = None,
        on_text: TextCallback | None = None,
    ) -> AgentReply:
        """user_turn: a message the user wrote (not a routine/system note); only those get day context.
        images: Anthropic `image` content blocks (base64) sent before the text.
        on_text: called with the partial reply text while it streams; the returned text is authoritative."""

        async def waiting() -> None:
            if on_text is not None:
                await on_text(WAITING_TEXT)

        try:
            await self._auto_reset(session_key)
        except Exception:
            log.exception("automatic session reset failed for %s", session_key)

        try:

            async def slotted() -> AgentReply:
                async with run_slot(self.run_slots, waiting, f"turn {session_key}"):
                    return await self._run(session_key, prompt, user_turn, is_dm, images, on_text)

            # the timeout covers the wait for a run slot too: a stuck queue never hangs a chat
            try:
                reply = await asyncio.wait_for(slotted(), timeout=self.cfg.timeout_seconds)
            except Exception as e:
                info = self.store.get(session_key)
                if not (info and info.sdk_session_id and session_gone(e)):
                    raise
                # The CLI keeps a chat's history on the machine it ran on: after a move to another machine (or
                # a cleaned ~/.claude) the stored id points nowhere. Start a fresh session once, don't fail.
                log.warning("claude session for %s is gone; starting a fresh one", session_key)
                self.reset(session_key)
                reply = await asyncio.wait_for(slotted(), timeout=self.cfg.timeout_seconds)
        except TimeoutError:
            log.warning("agent timed out for %s", session_key)
            return AgentReply(
                "Sorry, that took too long and I stopped. Try again or split the task.", is_error=True
            )
        except Exception:
            log.exception("agent failed for %s", session_key)
            return AgentReply("Sorry, something went wrong on my side (see logs).", is_error=True)
        b = self.budget
        if user_turn and b is not None and b.reached():
            if b.once(f"chat:{session_key}"):
                reply.text = f"{reply.text}\n\n_{b.notice()}_"
            if self.on_budget_reached is not None and b.once("budget:admin"):
                try:
                    await self.on_budget_reached(b.spent(), b.cap_usd)
                except Exception as e:
                    log.warning("budget note failed: %s", e)
        return reply

    async def _context_line(self, session_key: str, now: datetime, is_dm: bool) -> str | None:
        """Day-context line and glance block (fetched concurrently), joined; None when both empty."""
        hint = self.driving.hint() if self.driving is not None else None
        if self.context_provider is None:
            return hint
        calls = [self.context_provider.line(session_key, now, is_dm=is_dm)]
        glance = getattr(self.context_provider, "glance", None) if self.cfg.glance else None
        if glance is not None:
            calls.append(glance(session_key, now, is_dm=is_dm))
        results = await asyncio.gather(
            *(asyncio.wait_for(c, CONTEXT_TIMEOUT) for c in calls), return_exceptions=True
        )
        parts = [hint] if hint else []
        for r in results:
            if isinstance(r, BaseException):
                log.error("context provider failed for %s: %r", session_key, r)
            elif r:
                parts.append(r)
        return "\n".join(parts) or None

    async def _run(
        self,
        session_key: str,
        prompt: str,
        user_turn: bool = False,
        is_dm: bool = False,
        images: list[dict[str, Any]] | None = None,
        on_text: TextCallback | None = None,
    ) -> AgentReply:
        info = self.store.get(session_key)
        resume = info.sdk_session_id if info else None
        now = datetime.now().astimezone()
        kiosk = self.kiosk_only or is_kiosk_session(session_key)
        system_prompt = (
            kiosk_prompt(session_key) if kiosk else self._build_prompt(now)
        )  # no persona, notes or profile
        frozen = info.system_prompt if info and info.system_prompt else None
        change = ""
        if resume and frozen and frozen != system_prompt:
            # The static part changed (persona file, new agent...). A resumed session keeps its first system
            # prompt, so the change rides in this user turn; the new prompt is stored below (told once).
            change = prompt_change_note(frozen, system_prompt)
            log.info("system prompt outdated for %s: change told in this turn", session_key)
        texts: list[str] = []
        result: ResultMessage | None = None

        options = self._options(resume, system_prompt, self._model(session_key), session_key=session_key)
        if on_text is not None:
            options.include_partial_messages = True
        partial = ""
        t0 = time.perf_counter()
        context_ms = 0

        async def timed_context() -> str | None:
            nonlocal context_ms
            try:
                return await self._context_line(session_key, now, is_dm)
            finally:
                context_ms = _ms(t0)

        # fetched while the client starts: the turn waits for the slower of the two, not for both
        context = asyncio.ensure_future(timed_context()) if user_turn and not kiosk else None
        tools: Counter[str] = Counter()
        order: list[str] = []
        first_text_ms: int | None = None
        answered = Answered()
        async with contextlib.AsyncExitStack() as stack:
            if context is not None:
                stack.callback(context.cancel)  # no-op once done; no stray fetch when the start fails
            client = await stack.enter_async_context(ClaudeSDKClient(options=options))
            connect_ms = _ms(t0)
            line = await context if context is not None else None
            head = f"[{now:%a %d.%m.%Y %H:%M}]" + (f" {line}\n" if line else " ")
            if not resume and not kiosk:  # fresh session: profile, open items and notes ride in the user turn
                head = self._memory_block(now) + head
            head = change + head
            content = user_content(head + prompt, images)
            await client.query(content if isinstance(content, str) else _stream_one(content))
            async for msg in client.receive_response():
                answered.see(msg)
                if isinstance(msg, AssistantMessage):
                    uses = [b.name for b in msg.content if isinstance(b, ToolUseBlock)]
                    tools.update(n.rsplit("__", 1)[-1] for n in uses)
                    order.extend(uses)
                    if msg.parent_tool_use_id is None:
                        new = [b.text for b in msg.content if isinstance(b, TextBlock)]
                        if new and first_text_ms is None:
                            first_text_ms = _ms(t0)
                        texts.extend(new)
                elif isinstance(msg, StreamEvent) and on_text is not None:
                    if msg.parent_tool_use_id is not None:
                        continue
                    ev = msg.event
                    if ev.get("type") == "message_start":
                        partial = ""
                    delta = ev.get("delta") or {}
                    if ev.get("type") == "content_block_delta" and delta.get("type") == "text_delta":
                        partial += delta.get("text") or ""
                        if first_text_ms is None:
                            first_text_ms = _ms(t0)
                        try:
                            await on_text(partial)
                        except Exception:
                            log.exception("on_text callback failed for %s", session_key)
                elif isinstance(msg, ResultMessage):
                    result = msg
                elif isinstance(msg, RateLimitEvent):
                    self._record_rate_limit(msg)

        if result is None:
            return AgentReply("Sorry, I got no answer back.", is_error=True)

        usage = result.usage or {}
        total_ms = _ms(t0)
        n_tools = sum(tools.values())
        # the SDK reports a running total per session; take this turn's share before record_turn
        turn_cost = self.store.cost_delta(session_key, result.session_id, result.total_cost_usd)
        self._record_usage(
            "jarvis",
            session_key,
            result,
            turn_cost,
            model=options.model,
            answered=answered.model,
            total_ms=total_ms,
            tool_calls=n_tools,
        )
        self.store.record_turn(session_key, result.session_id, turn_cost, usage, system_prompt)
        self.store.set_sdk_total(session_key, result.total_cost_usd)

        text = (result.result or "").strip() or (texts[-1].strip() if texts else "")
        if result.is_error and not text:
            text = f"Sorry, I couldn't finish that ({result.subtype})."
        elif user_turn:
            self.tool_watch.observe(session_key, order, text)
        cache_read = int(usage.get("cache_read_input_tokens") or 0)
        total_in = int(usage.get("input_tokens") or 0) + int(usage.get("cache_creation_input_tokens") or 0)
        log.info(
            "turn done key=%s model=%s turns=%s in=%s cache_read=%s out=%s cost=%s error=%s "
            "ms: context=%s connect=%s first_text=%s total=%s api=%s tools=%s",
            session_key,
            answered.model or options.model,
            result.num_turns,
            total_in + cache_read,
            cache_read,
            usage.get("output_tokens") or 0,
            round(turn_cost, 5),
            result.is_error,
            context_ms,
            connect_ms,
            first_text_ms if first_text_ms is not None else "-",
            total_ms,
            result.duration_api_ms,
            _tool_summary(tools),
        )
        return AgentReply(
            text=text or "(no reply)",
            session_id=result.session_id,
            cost_usd=turn_cost,
            is_error=result.is_error,
        )

    async def oneshot(
        self,
        prompt: str,
        *,
        source: str,
        ref: str,
        model: str | None = None,
        images: list[dict[str, Any]] | None = None,
        minimal: bool = False,
    ) -> str | None:
        """One stateless, tool-less model call with the persona system prompt (incl. MEMORY.md and
        notes, without the features' tool notes), or a minimal one when `minimal`. Raises on failure."""
        system = (
            MINIMAL_PROMPT
            if minimal
            else self._build_prompt(datetime.now().astimezone(), with_memory=True, tool_notes=False)
        )
        options = self._options(None, system, model or self.cfg.model, summary=True)
        answered = Answered()
        options.tools = []  # no history to resume, so not even ToolSearch (kept for summaries of a session)
        result: ResultMessage | None = None
        async with (
            run_slot(self.run_slots, label=f"{source} {ref}"),
            ClaudeSDKClient(options=options) as client,
        ):
            content = user_content(prompt, images)
            await client.query(content if isinstance(content, str) else _stream_one(content))
            async for msg in client.receive_response():
                answered.see(msg)
                if isinstance(msg, ResultMessage):
                    result = msg
                elif isinstance(msg, RateLimitEvent):
                    self._record_rate_limit(msg)
        if result is None or result.is_error:
            detail = (result.result or result.subtype) if result else "no result"
            raise RuntimeError(f"no usable answer from the model: {str(detail)[:200]}")
        if self.usage_store is not None:
            try:
                self.usage_store.record(
                    source,
                    ref,
                    options.model,
                    result.usage,
                    result.total_cost_usd,
                    answered=answered.model,
                )
            except Exception:
                log.exception("could not record usage")
        return (result.result or "").strip() or None

    async def probe(
        self, prompt: str, hook: Callable[..., Awaitable[dict[str, Any]]], *, model: str | None = None
    ) -> ProbeResult:
        """One throwaway turn (no stored session, no usage row) with `hook` as the only PreToolUse hook,
        so the caller can record and deny every tool call (tool-choice regression, regression/)."""
        now = datetime.now().astimezone()
        options = self._options(
            None, self._build_prompt(now), model or self.cfg.model, session_key="regression:probe"
        )
        # a hook that fails must block the call: nothing may ever run here
        options.hooks = {"PreToolUse": [HookMatcher(matcher=None, hooks=[hook], on_failure="block")]}
        options.max_turns = min(options.max_turns or 6, 6)
        out, answered = ProbeResult(), Answered()
        async with run_slot(self.run_slots, label="regression"), ClaudeSDKClient(options=options) as client:
            await client.query(f"[{now:%a %d.%m.%Y %H:%M}] {prompt}")
            async for msg in client.receive_response():
                answered.see(msg)
                if isinstance(msg, RateLimitEvent):
                    self._record_rate_limit(msg)
                elif isinstance(msg, ResultMessage):
                    out.text, out.cost_usd = (msg.result or "").strip(), msg.total_cost_usd or 0.0
                    out.error = (msg.subtype or "error") if msg.is_error else ""
        out.model = answered.model
        return out

    async def summarize_and_reset(self, session_key: str) -> str | None:
        info = self.store.get(session_key)
        if self.kiosk_only or is_kiosk_session(session_key):
            # shared display: nothing is summarized into the owner's notes
            self.reset(session_key)
            return None
        if not info or not info.sdk_session_id or info.turns < self.cfg.summary_min_turns:
            # Nothing (or too little) to summarize: skip the extra model call.
            self.reset(session_key)
            return None
        try:
            options = self._options(
                info.sdk_session_id,
                info.system_prompt or self._build_prompt(datetime.now().astimezone()),
                self._summary_model(session_key),
                summary=True,
            )
            result: ResultMessage | None = None
            answered = Answered()
            async with (
                run_slot(self.run_slots, label=f"summary {session_key}"),
                ClaudeSDKClient(options=options) as client,
            ):
                await client.query(SUMMARY_PROMPT)
                async for msg in client.receive_response():
                    answered.see(msg)
                    if isinstance(msg, ResultMessage):
                        result = msg
                    elif isinstance(msg, RateLimitEvent):
                        self._record_rate_limit(msg)
            if result is None or result.is_error:
                raise RuntimeError(f"summary call failed: {result.subtype if result else 'no result'}")
            # the resumed session's total is a running one: record only this call's share
            cost = self.store.cost_delta(session_key, result.session_id, result.total_cost_usd)
            self._record_usage(
                "summary", session_key, result, cost, model=options.model, answered=answered.model
            )
        except Exception as e:
            delay = retry_delay(self.rate_limit_store)
            self._summary_retry_at[session_key] = datetime.now().astimezone() + delay
            log.exception("summarize failed for %s; session kept, retry in %s", session_key, delay)
            raise SummaryError(str(e)) from e
        text = (result.result or "").strip()
        summary = None
        if text and text.upper().strip(". ") != "NONE":
            append_daily_summary(self.cfg.workspace, text, datetime.now().astimezone())
            summary = text
        self._summary_retry_at.pop(session_key, None)
        self.reset(session_key)
        return summary

    def needs_daily_reset(self, session_key: str, now: datetime) -> bool:
        hour = self.cfg.daily_reset_hour
        info = self.store.get(session_key)
        if hour is None or not info or not info.created_at:
            return False
        local = now.astimezone()
        boundary = local.replace(hour=hour, minute=0, second=0, microsecond=0)
        if local < boundary:
            boundary -= timedelta(days=1)
        created = datetime.fromisoformat(info.created_at)
        if created.tzinfo is None:
            created = created.replace(tzinfo=UTC)
        return created < boundary

    def current_model(self, session_key: str) -> str:
        return self._model(session_key) or "default"

    def model_aliases(self) -> dict[str, str]:
        return dict(self.cfg.models)

    def set_model(self, session_key: str, alias: str) -> str:
        alias = alias.strip().lower()
        if alias == "default":
            self.store.set_model(session_key, None)
            return self.resolve_model(self.cfg.model) or "default"
        model = self.cfg.models.get(alias)
        if model is None:
            options = ", ".join([*self.cfg.models, "default"])
            raise ValueError(f"Unknown model '{alias}'. Available: {options}")
        self.store.set_model(session_key, alias)  # not the ID: a new generation in the config applies at once
        return model

    def reset(self, session_key: str) -> None:
        self.store.reset(session_key)

    def _answered_note(self, session_key: str) -> str:
        """` · last answer: <model>` for /status, marked when it is not the configured model."""
        row = None
        if self.usage_store is not None and hasattr(self.usage_store, "last_run"):
            row = self.usage_store.last_run("jarvis", session_key)
        if row is None or row["configured_model"] is None:
            return ""
        configured = row["configured_model"]
        differs = f" ⚠️ configured was {configured}" if configured else " (Claude Code's default)"
        return f" · last answer: {row['model']}" + ("" if same_model(configured, row["model"]) else differs)

    def status(self, session_key: str) -> str:
        info = self.store.get(session_key)
        sid = info.sdk_session_id if info else None
        lines = [
            f"model: {self.current_model(session_key)}{self._answered_note(session_key)}",
            f"session: {sid[:8] + '…' if sid else 'new'}",
            f"turns: {info.turns if info else 0}",
        ]
        if info:
            pct = round(100 * info.cache_read_tokens / info.input_tokens) if info.input_tokens else 0
            lines.append(
                f"tokens: last turn {info.last_input_tokens} in, "
                f"session {info.input_tokens} in / {info.output_tokens} out ({pct}% cached)"
            )
        lines.append(f"usage this session (API-equivalent): ${info.cost_usd if info else 0.0:.3f}")
        if info and info.created_at:
            started = datetime.fromisoformat(info.created_at).astimezone()
            lines.append(f"started {started:%H:%M, %d.%m.%Y}")
        return "\n".join(lines)
