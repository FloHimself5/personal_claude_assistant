"""Environment for the Claude CLI child processes: without the assistant's own keys.

``.env`` is loaded into this process's environment, and a child process inherits all of it. The CLI (and
whatever it starts: an agent's shell commands, an MCP server of a project) needs none of the keys the
Python side uses, so they are handed over empty. The Claude login itself (``ANTHROPIC_API_KEY``, the CLI's
own token variables) is never touched."""

from __future__ import annotations

import os
import re
from collections.abc import Iterable, Mapping

OWN_KEYS: tuple[str, ...] = (
    "DISCORD_TOKEN",
    "DASHBOARD_TOKEN",
    "BRAVE_API_KEY",
    "TOMTOM_API_KEY",
    "ZEPP_EMAIL",
    "ZEPP_PASSWORD",
    "OWNTRACKS_USER",
    "OWNTRACKS_PASSWORD",
    "TS_AUTHKEY",
)
"""Keys only this process reads (instances/secrets_state.py lists the same names for the console), and the
Tailscale sidecar's key, which docker-compose.yml has the user put into the same container env file."""

KEEP_PREFIXES = ("ANTHROPIC_", "CLAUDE_")
"""Never withheld, even when config.yaml names such a variable: the CLI signs in with these."""

_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
_configured: set[str] = set()


def register(names: Iterable[str | None]) -> None:
    """Add variable names that config.yaml points at (mail and plug credentials). Names only."""
    for name in names:
        if name and _NAME.match(name) and not name.upper().startswith(KEEP_PREFIXES):
            _configured.add(name)


def configured_names(settings: object) -> list[str]:
    """The ``*_env`` names of a loaded config: mail listener user/password, plug user/password."""
    names: list[str] = []
    ml = getattr(settings, "mail_listener", None)
    names += [getattr(ml, "user_env", None), getattr(ml, "password_env", None)]
    for device in getattr(getattr(settings, "plugs", None), "devices", None) or []:
        names += [getattr(device, "user_env", None), getattr(device, "password_env", None)]
    return [n for n in names if n]


def withheld_env(environ: Mapping[str, str] | None = None) -> dict[str, str]:
    """``{name: ""}`` for every own key that is set, to merge into a child's environment.

    Empty rather than removed: the SDK merges its ``env`` option over the inherited environment and has
    no way to drop a variable."""
    environ = os.environ if environ is None else environ
    return {name: "" for name in sorted({*OWN_KEYS, *_configured}) if environ.get(name)}
