"""Optional dependency extras: import lazily, and say how to install what is missing."""

from __future__ import annotations

from importlib import import_module
from importlib.util import find_spec
from typing import Any


class MissingExtra(RuntimeError):
    """An optional package is not installed; the message says which extra to enable."""

    def __init__(self, extra: str, module: str):
        self.extra = extra
        self.module = module
        super().__init__(f"{module} is not installed; enable with: uv sync --extra {extra}")


def has_module(name: str) -> bool:
    try:
        return find_spec(name) is not None
    except (ImportError, ValueError):
        return False


def require(module: str, extra: str) -> Any:
    """Import `module` or raise `MissingExtra(extra, module)`."""
    try:
        return import_module(module)
    except ImportError as e:
        raise MissingExtra(extra, module) from e
