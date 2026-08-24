from pathlib import Path

import pytest

from core.path_sandbox import PathSandbox
from events.bus import EventBus


@pytest.fixture
def tmp_root(tmp_path: Path) -> Path:
    """A temporary project root directory."""
    return tmp_path


@pytest.fixture
def sandbox(tmp_root: Path) -> PathSandbox:
    return PathSandbox(tmp_root)


@pytest.fixture
def recorded_events() -> list:
    """Plain list that a recording_bus appends every posted Event to."""
    return []


@pytest.fixture
def recording_bus(recorded_events: list) -> EventBus:
    return EventBus(on_post=recorded_events.append)
