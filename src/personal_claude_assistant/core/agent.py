"""The master agent: one Claude Agent SDK conversation per chat."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from claude_agent_sdk import (
    AssistantMessage,
    ClaudeAgentOptions,
    ClaudeSDKClient,
    HookMatcher,
    ResultMessage,
    TextBlock,
)

from ..config import AgentConfig
from .guard import FILE_TOOLS_MATCHER, make_workspace_guard
from .prompt import build_system_prompt
from .sessions import SessionStore

log = logging.getLogger(__name__)


@dataclass
class AgentReply:
    text: str
    session_id: str | None = None
    cost_usd: float | None = None
    is_error: bool = False


class AgentRunner(Protocol):
    async def run(self, session_key: str, prompt: str) -> AgentReply: ...
    def reset(self, session_key: str) -> None: ...
    def status(self, session_key: str) -> str: ...


class MasterAgent:
    """Runs the master agent. Sessions are persisted in a SessionStore (SQLite)."""

    def __init__(
        self, cfg: AgentConfig, store: SessionStore, prompt_fragments: list[str] | None = None
    ) -> None:
        self.cfg = cfg
        self.store = store
        self.prompt_fragments = prompt_fragments or []
        cfg.workspace.mkdir(parents=True, exist_ok=True)

    def _options(self, resume: str | None) -> ClaudeAgentOptions:
        tools = list(self.cfg.builtin_tools)
        return ClaudeAgentOptions(
            system_prompt=build_system_prompt(
                self.cfg.workspace, self.cfg.prompt_files, self.prompt_fragments
            ),
            cwd=str(self.cfg.workspace),
            tools=tools,
            allowed_tools=tools,
            permission_mode="dontAsk",  # anything not explicitly allowed is denied, never prompts
            setting_sources=[],  # isolate from ~/.claude and project settings; we build the prompt
            model=self.cfg.model,
            max_turns=self.cfg.max_turns,
            max_budget_usd=self.cfg.max_budget_usd_per_message,
            resume=resume,
            hooks={
                "PreToolUse": [
                    HookMatcher(
                        matcher=FILE_TOOLS_MATCHER,
                        hooks=[make_workspace_guard(self.cfg.workspace)],
                    )
                ]
            },
            stderr=lambda line: log.debug("claude: %s", line),
        )

    async def run(self, session_key: str, prompt: str) -> AgentReply:
        try:
            return await asyncio.wait_for(self._run(session_key, prompt), timeout=self.cfg.timeout_seconds)
        except TimeoutError:
            log.warning("agent timed out for %s", session_key)
            return AgentReply(
                "Sorry, that took too long and I stopped. Try again or split the task.", is_error=True
            )
        except Exception:
            log.exception("agent failed for %s", session_key)
            return AgentReply("Sorry, something went wrong on my side (see logs).", is_error=True)

    async def _run(self, session_key: str, prompt: str) -> AgentReply:
        info = self.store.get(session_key)
        resume = info.sdk_session_id if info else None
        texts: list[str] = []
        result: ResultMessage | None = None

        async with ClaudeSDKClient(options=self._options(resume)) as client:
            await client.query(prompt)
            async for msg in client.receive_response():
                if isinstance(msg, AssistantMessage) and msg.parent_tool_use_id is None:
                    texts.extend(b.text for b in msg.content if isinstance(b, TextBlock))
                elif isinstance(msg, ResultMessage):
                    result = msg

        if result is None:
            return AgentReply("Sorry, I got no answer back.", is_error=True)

        self.store.record_turn(session_key, result.session_id, result.total_cost_usd)

        text = (result.result or "").strip() or (texts[-1].strip() if texts else "")
        if result.is_error and not text:
            text = f"Sorry, I couldn't finish that ({result.subtype})."
        log.info(
            "turn done key=%s turns=%s cost=%s error=%s",
            session_key,
            result.num_turns,
            result.total_cost_usd,
            result.is_error,
        )
        return AgentReply(
            text=text or "(no reply)",
            session_id=result.session_id,
            cost_usd=result.total_cost_usd,
            is_error=result.is_error,
        )

    def reset(self, session_key: str) -> None:
        self.store.reset(session_key)

    def status(self, session_key: str) -> str:
        info = self.store.get(session_key)
        sid = info.sdk_session_id if info else None
        lines = [
            f"model: {self.cfg.model or 'default'}",
            f"session: {sid[:8] + '…' if sid else 'new'}",
            f"turns: {info.turns if info else 0}",
            f"usage this session (API-equivalent): ${info.cost_usd if info else 0.0:.3f}",
        ]
        if info and info.created_at:
            started = datetime.fromisoformat(info.created_at).astimezone()
            lines.append(f"started {started:%H:%M, %d.%m.%Y}")
        return "\n".join(lines)
