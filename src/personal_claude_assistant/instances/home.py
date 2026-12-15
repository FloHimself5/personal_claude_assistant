"""Where an instance lives: ``<root>/instances/<name>/`` (root ``~/Jarvis``, env ``JARVIS_ROOT``).

``JARVIS_HOME`` names the active instance folder (set by ``assistant --instance`` and the per-instance
launchd job); without it everything resolves from the working directory as before."""

from __future__ import annotations

import os
import re
from pathlib import Path

from ..util.osinfo import log_root

HOME_ENV = "JARVIS_HOME"
ROOT_ENV = "JARVIS_ROOT"
DEFAULT_ROOT = "~/Jarvis"
NAME_RE = re.compile(r"[a-z0-9][a-z0-9_-]{0,31}")


def jarvis_root() -> Path:
    return Path(os.environ.get(ROOT_ENV) or DEFAULT_ROOT).expanduser().resolve()


def valid_name(name: str) -> bool:
    return bool(NAME_RE.fullmatch(name))


def instance_dir(name: str, root: Path | None = None) -> Path:
    if not valid_name(name):
        raise ValueError(f"invalid instance name {name!r} (lowercase letters, digits, - and _)")
    return (root or jarvis_root()) / "instances" / name


def resolve_instance(spec: str | Path) -> Path:
    """A folder path (contains a separator, starts with ~ or ., or exists) or a registry name.
    A forward slash counts on every OS: Windows accepts it in paths, but ``os.sep`` is the backslash there."""
    s = str(spec)
    # "/" too: Windows accepts it in paths (C:/Users/x/inst), and os.sep is only the backslash there
    if os.sep in s or "/" in s or s.startswith(("~", ".")) or Path(s).is_dir():
        return Path(s).expanduser().resolve()
    return instance_dir(s)


def active_home() -> Path | None:
    """The instance folder from ``JARVIS_HOME`` (None: classic mode, working directory)."""
    v = os.environ.get(HOME_ENV)
    return Path(v).expanduser().resolve() if v else None


def base_dir() -> Path:
    """Folder that holds config.yaml, .env, data/ and workspace/."""
    return active_home() or Path.cwd()


def activate(home: Path) -> Path:
    """Make ``home`` the active instance: export ``JARVIS_HOME`` and change into it."""
    home = Path(home).expanduser().resolve()
    if not home.is_dir():
        raise FileNotFoundError(f"instance folder {home} does not exist (create it: jarvis-instances new)")
    os.environ[HOME_ENV] = str(home)
    os.chdir(home)
    return home


def label(name: str | None) -> str:
    """launchd label: the classic single service keeps ``.bot``."""
    return f"com.personal-claude-assistant.{name}" if name else "com.personal-claude-assistant.bot"


def unit_name(name: str | None) -> str:
    """systemd user unit (Linux) for an instance, or for the classic single service."""
    return f"personal-claude-assistant-{name}.service" if name else "personal-claude-assistant.service"


def task_name(name: str | None) -> str:
    """Task Scheduler task (Windows) for an instance, or for the classic single service."""
    return f"personal-claude-assistant-{name}" if name else "personal-claude-assistant"


def unit_for_label(label: str) -> str:
    """The systemd unit that corresponds to a launchd label (anything else is taken as a unit name)."""
    prefix = "com.personal-claude-assistant."
    if not label.startswith(prefix):
        return label
    name = label[len(prefix) :]
    return unit_name(None if name == "bot" else name)


def instance_for_label(label: str) -> str | None:
    """The instance name behind a launchd label or a Task Scheduler task name (None: the classic single
    service). Raises ValueError for a name that is not one of ours."""
    for prefix, classic in (("com.personal-claude-assistant.", "bot"), ("personal-claude-assistant-", "")):
        if label.startswith(prefix) and label != prefix:
            name = label[len(prefix) :]
            return None if name == classic else name
    if label == task_name(None):
        return None
    raise ValueError(f"{label!r} is not a service of this assistant")


def log_file(name: str | None) -> Path:
    suffix = f"-{name}" if name else ""
    return log_root().expanduser() / f"personal-claude-assistant{suffix}.log"
