"""Shared fixtures; the fakes live in tests/fakes.py and are imported here so test files can use either."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))

from fakes import FakeAgent, FakeChannel  # noqa: E402


@pytest.fixture
def fake_channel() -> FakeChannel:
    return FakeChannel()


@pytest.fixture
def fake_agent() -> FakeAgent:
    return FakeAgent()
