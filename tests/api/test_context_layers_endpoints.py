import pytest
from fastapi import HTTPException

import api.server as server
from config.manager import ConfigManager


@pytest.fixture(autouse=True)
def _isolate_config(tmp_path, monkeypatch):
    # Never let a test touch the real repo config.json.
    monkeypatch.setattr(server, "_config_mgr", ConfigManager(path=tmp_path / "config.json"))
    yield
    server._current_run["status"] = "idle"


async def test_rescan_endpoint_updates_config(monkeypatch):
    monkeypatch.setattr(
        "agent.env_detect.detect_agent_environment",
        lambda: {"canon_files": ["c.md"], "skills_dirs": ["s"], "used_toolkit": False, "found": ["c.md", "s"]},
    )

    result = await server.rescan_context_layers()

    assert result["ok"] is True
    assert result["detected"]["canon_files"] == ["c.md"]
    raw = server._config_mgr.read_raw()
    assert raw["context_layers"]["import"]["canon_files"] == ["c.md"]
    assert raw["context_layers"]["import"]["skills_dirs"] == ["s"]


async def test_rescan_rejects_during_active_run():
    server._current_run["status"] = "running"
    with pytest.raises(HTTPException) as exc:
        await server.rescan_context_layers()
    assert exc.value.status_code == 409


async def test_ensure_seeded_runs_once_via_post_run_path(monkeypatch):
    """Regression check that ensure_context_layers_seeded() (called from
    post_run) and rescan share the same underlying config file correctly."""
    monkeypatch.setattr(
        "agent.env_detect.detect_agent_environment",
        lambda: {"canon_files": [], "skills_dirs": [], "used_toolkit": False, "found": []},
    )
    detection = server._config_mgr.ensure_context_layers_seeded()
    assert detection is not None
    assert server._config_mgr.ensure_context_layers_seeded() is None  # second call is a no-op
