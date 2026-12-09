"""Let Jarvis answer a delegated agent's question when its memory already knows the answer."""

from __future__ import annotations

import logging
import re
from collections.abc import Awaitable, Callable

from .registry import AgentSpec, confirm_keywords
from .store import Job

log = logging.getLogger(__name__)

# Questions that ask for permission stay with the user, whatever memory says.
APPROVAL_WORDS = (
    "approv", "allow", "permission", "confirm", "go ahead", "proceed", "ok to", "okay to",
    "delet", "remov", "send", "pay", "purchas", "einverstanden", "freigeb", "lösch",
    "plan", "shall i", "should i", "soll ich",
)  # fmt: skip

PROMPT = (
    "A helper agent ({agent}) working for the user asks:\n{question}\n{options}"
    "Answer only if the user's memory/notes above clearly settle it. Reply with exactly one line: "
    "`ANSWER: <{kind}>` or `ASK_USER` (unsure, a matter of taste, or an approval)."
)

Oneshot = Callable[..., Awaitable[str | None]]


def is_approval(spec: AgentSpec | None, question: str) -> bool:
    q = question.lower()
    stems = list(APPROVAL_WORDS) + (confirm_keywords(spec) if spec else [])
    return any(s in q for s in stems)


def parse_answer(text: str | None, options: list[str] | None) -> str | None:
    m = re.search(r"ANSWER:\s*(.+)", text or "")
    if m is None:
        return None
    answer = m.group(1).strip().strip("`\"' ")
    if not answer:
        return None
    if options:
        exact = {o.lower(): o for o in options}
        return exact.get(answer.lower())  # must pick one of the options
    return answer


class AutoAnswerer:
    """Callable(job, question, options) -> answer or None (= ask the user)."""

    def __init__(self, oneshot: Oneshot, registry: dict[str, AgentSpec], model: str | None = None) -> None:
        self.oneshot = oneshot
        self.registry = registry
        self.model = model

    async def __call__(self, job: Job, question: str, options: list[str] | None = None) -> str | None:
        if not question.strip() or is_approval(self.registry.get(job.agent), question):
            return None
        opts = f"Options: {' | '.join(options)}\n" if options else ""
        prompt = PROMPT.format(
            agent=job.agent, question=question, options=opts, kind="exact option" if options else "answer"
        )
        try:
            text = await self.oneshot(prompt, source="auto_answer", ref=job.id, model=self.model)
        except Exception:
            log.exception("auto-answer failed for job %s", job.id)
            return None
        return parse_answer(text, options)
