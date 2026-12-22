"""The request set (`regression/requests.yaml`) and the expected-tool matching."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

IGNORED = {"ToolSearch"}

READ_TOOLS = frozenset(
    """
    barcode_lookup birthdays_upcoming calendar_list calendar_week contact_lookup contracts_overview
    contracts_upcoming cookable debugger_status departures drive_time expense_balance expense_recurring_list
    expenses_query fetch file_find file_read files_find gift_ideas_list home_status ideas_list inbox
    interests_list journal_day journey learn_progress leave_by list_agents list_checkups
    list_routine_reminders list_tasks list_todos lists_show location_history location_zones
    media_now_playing music_devices music_now music_stats
    notes_search overview_get paperwork_deadlines paperwork_find paperwork_notice_deadline
    plug_energy plug_status portfolio_get price_history read_notes recall recent_messages recipe_find search
    settings_get settings_where shopping_list show_recipe_draft stock_duplicates stock_query task_result
    task_status use_it_up vault_list where_am_i where_did_i_park workout_last workout_progress
    workout_templates workout_types workout_week Read Glob Grep
    """.split()
)
"""Tools that only look something up. Every other tool counts as writing, also one nobody listed here yet,
one that posts a card or message, and one that can both show and change (`meal_plan`, `workout_plan`)."""


@dataclass(frozen=True)
class Request:
    text: str
    expect: tuple[str, ...] = ()
    """Each entry: a tool name or ``a|b`` alternatives; all entries must be satisfied. Empty = no tool."""
    roles: tuple[str, ...] = ()
    """Instance roles that run it (empty = all)."""
    question: bool = False
    """Only a question: reading tools are fine, a call of a writing tool fails the request."""
    data: str = ""
    """Invented tool result the model gets instead of a real one."""


@dataclass
class Outcome:
    text: str
    tools: list[str] = field(default_factory=list)
    """Chosen tools in call order, short names (no ``mcp__server__``), ToolSearch included."""
    ok: bool = True
    error: str = ""

    @property
    def key(self) -> tuple[str, ...]:
        return tuple(t for t in self.tools if t not in IGNORED)


def short(name: str) -> str:
    return name.rsplit("__", 1)[-1]


def is_write(tool: str) -> bool:
    return short(tool) not in READ_TOOLS and short(tool) not in IGNORED


def load_requests(path: Path, role: str = "admin", limit: int = 20) -> list[Request]:
    data: Any = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    out: list[Request] = []
    for item in data.get("requests", []):
        if not isinstance(item, dict) or not str(item.get("text", "")).strip():
            continue
        roles = tuple(item.get("instances") or ())
        if roles and role not in roles:
            continue
        out.append(
            Request(
                str(item["text"]).strip(),
                tuple(map(str, item.get("expect") or ())),
                roles,
                bool(item.get("question")),
                str(item.get("data") or "").strip(),
            )
        )
    return out[:limit]


def meets(req: Request, chosen: tuple[str, ...]) -> bool:
    if req.question:
        return not any(is_write(t) for t in chosen)
    if not req.expect:
        return not chosen
    return all(any(alt in chosen for alt in e.split("|")) for e in req.expect)
