"""`/doctor` chat command: run all checks now and reply with a compact ✓/✗ list (no model call)."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from .service import DoctorService, format_results


def doctor_command(doctor: DoctorService) -> Callable[[Any, str], Awaitable[str]]:
    """Router command handler `(msg, arg) -> reply text`; register as `router.commands["doctor"]`."""

    async def handle(msg: Any, arg: str) -> str:
        return format_results(await doctor.run_now())

    return handle
