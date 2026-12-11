"""`/doctor` chat command: run all checks now and reply with a compact ✓/✗ list (no model call)."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from .service import DoctorService, format_results, is_system_check


def doctor_command(doctor: DoctorService, own_only: bool = False) -> Callable[[Any, str], Awaitable[str]]:
    """Router command handler `(msg, arg) -> reply text`; register as `router.commands["doctor"]`.
    `own_only` (a user instance): only the user's own connection checks, not the machine's."""

    async def handle(msg: Any, arg: str) -> str:
        results = await doctor.run_now()
        if own_only:
            results = [c for c in results if not is_system_check(c.name)]
        return format_results(results)

    return handle
