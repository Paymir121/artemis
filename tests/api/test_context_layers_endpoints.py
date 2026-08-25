import pytest
from fastapi import HTTPException

import api.server as server
from config.manager import ConfigManager


@pytest.fixture(autouse=True)
def _isolate_config(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "_config_mgr", ConfigManager(path=tmp_path / "config.json"))
    yield
    server._current_run.reset()


async def test_rescan_endpoint_seeds_profile_without_rewriting_import(monkeypatch):
    monkeypatch.setattr("agent.env_detect.seed_user_profile", lambda: ["vault/INDEX.md"])
    server._config_mgr.write_raw({
        "context_layers": {"import": {"canon_files": ["keep-me.md"], "skills_dirs": []}},
    })

    result = await server.rescan_context_layers()

    assert result["ok"] is True
    assert result["detected"]["copied"] == ["vault/INDEX.md"]
    raw = server._config_mgr.read_raw()
    assert raw["context_layers"]["import"]["canon_files"] == ["keep-me.md"]


async def test_rescan_rejects_during_active_run():
    server._current_run.status = "running"
    with pytest.raises(HTTPException) as exc:
        await server.rescan_context_layers()
    assert exc.value.status_code == 409


async def test_ensure_seeded_runs_once_via_post_run_path(monkeypatch):
    monkeypatch.setattr("agent.env_detect.seed_user_profile", lambda: [])
    detection = server._config_mgr.ensure_context_layers_seeded()
    assert detection is not None
    assert detection["seeded_section"] is True
    assert server._config_mgr.ensure_context_layers_seeded() is None
