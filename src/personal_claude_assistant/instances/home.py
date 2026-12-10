"""Where an instance lives: ``<root>/instances/<name>/`` (root ``~/Jarvis``, env ``JARVIS_ROOT``).

``JARVIS_HOME`` names the active instance folder (set by ``assistant --instance`` and the per-instance
launchd job); without it everything resolves from the working directory as before."""

from __future__ import annotations

import os
import re
from pathlib import Path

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
    """A folder path (contains a separator, starts with ~ or ., or exists) or a registry name."""
    s = str(spec)
    if os.sep in s or s.startswith(("~", ".")) or Path(s).is_dir():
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


def default_name(home: Path) -> str:
    return Path(home).name


def label(name: str | None) -> str:
    """launchd label: the classic single service keeps ``.bot``."""
    return f"com.personal-claude-assistant.{name}" if name else "com.personal-claude-assistant.bot"


def log_file(name: str | None) -> Path:
    suffix = f"-{name}" if name else ""
    return Path.home() / "Library/Logs" / f"personal-claude-assistant{suffix}.log"
