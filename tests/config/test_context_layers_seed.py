import json
from pathlib import Path

import pytest

from config.manager import ConfigManager


@pytest.fixture
def cfg_path(tmp_path: Path) -> Path:
    return tmp_path / "config.json"


def test_seeds_empty_import_when_section_missing(cfg_path, tmp_path, monkeypatch):
    monkeypatch.setattr(
        "agent.env_detect.seed_user_profile",
        lambda: ["ARTEMIS.md"],
    )
    mgr = ConfigManager(path=cfg_path)

    result = mgr.ensure_context_layers_seeded()

    assert result is not None
    assert result["copied"] == ["ARTEMIS.md"]
    assert result["seeded_section"] is True
    raw = mgr.read_raw()
    assert raw["context_layers"]["import"]["canon_files"] == []
    assert raw["context_layers"]["import"]["skills_dirs"] == []


def test_does_not_reseed_section_when_already_exists(cfg_path, monkeypatch):
    cfg_path.write_text(
        json.dumps({"context_layers": {"import": {"canon_files": ["kept.md"], "skills_dirs": []}}}),
        encoding="utf-8",
    )
    calls = {"n": 0}

    def _seed():
        calls["n"] += 1
        return []

    monkeypatch.setattr("agent.env_detect.seed_user_profile", _seed)
    mgr = ConfigManager(path=cfg_path)

    result = mgr.ensure_context_layers_seeded()

    assert result is None
    assert calls["n"] == 1
    assert mgr.read_raw()["context_layers"]["import"]["canon_files"] == ["kept.md"]


def test_does_not_overwrite_a_manual_edit_on_second_call(cfg_path, monkeypatch):
    monkeypatch.setattr("agent.env_detect.seed_user_profile", lambda: [])
    mgr = ConfigManager(path=cfg_path)
    mgr.ensure_context_layers_seeded()

    current = mgr.read_raw()
    current["context_layers"]["import"]["canon_files"] = ["user-edited.md"]
    mgr.write_raw(current)

    result = mgr.ensure_context_layers_seeded()

    assert result is None
    assert mgr.read_raw()["context_layers"]["import"]["canon_files"] == ["user-edited.md"]


def test_seed_preserves_other_untouched_config(cfg_path, monkeypatch):
    cfg_path.write_text(json.dumps({"llm": {"model": "my-model"}}), encoding="utf-8")
    monkeypatch.setattr("agent.env_detect.seed_user_profile", lambda: [])
    mgr = ConfigManager(path=cfg_path)

    mgr.ensure_context_layers_seeded()

    raw = mgr.read_raw()
    assert raw["llm"]["model"] == "my-model"
    assert "context_layers" in raw


def test_load_snapshot_empty_import_after_seed(cfg_path, monkeypatch):
    monkeypatch.setattr("agent.env_detect.seed_user_profile", lambda: [])
    mgr = ConfigManager(path=cfg_path)
    mgr.ensure_context_layers_seeded()

    snap = mgr.load_snapshot()
    assert snap.context_layers_import_canon == ()
    assert snap.context_layers_import_skills == ()
    assert snap.context_layers_vault_path == "~/.artemis/vault"
    assert snap.context_layers_max_index_bytes == 2000
