from pathlib import Path

import pytest

from core.path_sandbox import PathSandbox
from events.bus import EventBus
from sessions.manager import SessionMemoryStore, SessionStore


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


def make_session_memory(project_root) -> SessionMemoryStore:
    store = SessionStore(db_path=":memory:")
    sid = store.create_session(project_root=str(project_root), task="test")
    return SessionMemoryStore(store, sid)


@pytest.fixture(autouse=True)
def _isolate_artemis_profile(tmp_path, monkeypatch):
    """Keep unit tests off the real ~/.artemis and repo .artemis templates."""
    user = tmp_path / "_artemis_user" / ".artemis"
    install = tmp_path / "_artemis_install_empty"
    monkeypatch.setattr("agent.context_layers.global_profile_dir", lambda: user)
    monkeypatch.setattr("agent.context_layers.install_profile_dir", lambda: install)
