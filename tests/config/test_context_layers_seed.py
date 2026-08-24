import json
from pathlib import Path

import pytest

from config.manager import ConfigManager


@pytest.fixture
def cfg_path(tmp_path: Path) -> Path:
    return tmp_path / "config.json"


def _detection(**overrides):
    base = {"canon_files": [], "skills_dirs": [], "used_toolkit": False, "found": []}
    base.update(overrides)
    return base


def test_seeds_context_layers_when_missing(cfg_path, monkeypatch):
    monkeypatch.setattr(
        "agent.env_detect.detect_agent_environment",
        lambda: _detection(canon_files=["C:\\x\\CLAUDE.md"], skills_dirs=["C:\\x\\skills"], used_toolkit=True),
    )
    mgr = ConfigManager(path=cfg_path)

    detection = mgr.ensure_context_layers_seeded()

    assert detection is not None
    assert detection["used_toolkit"] is True
    raw = mgr.read_raw()
    assert raw["context_layers"]["import"]["canon_files"] == ["C:\\x\\CLAUDE.md"]
    assert raw["context_layers"]["import"]["skills_dirs"] == ["C:\\x\\skills"]


def test_does_not_reseed_when_section_already_exists(cfg_path, monkeypatch):
    cfg_path.write_text(
        json.dumps({"context_layers": {"import": {"canon_files": ["kept.md"], "skills_dirs": []}}}),
        encoding="utf-8",
    )
    calls = {"n": 0}

    def _detect():
        calls["n"] += 1
        return _detection(canon_files=["should-not-appear.md"])

    monkeypatch.setattr("agent.env_detect.detect_agent_environment", _detect)
    mgr = ConfigManager(path=cfg_path)

    result = mgr.ensure_context_layers_seeded()

    assert result is None
    assert calls["n"] == 0  # detection never even ran
    assert mgr.read_raw()["context_layers"]["import"]["canon_files"] == ["kept.md"]


def test_does_not_overwrite_a_manual_edit_on_second_call(cfg_path, monkeypatch):
    monkeypatch.setattr(
        "agent.env_detect.detect_agent_environment",
        lambda: _detection(canon_files=["first.md"]),
    )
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
    monkeypatch.setattr("agent.env_detect.detect_agent_environment", lambda: _detection())
    mgr = ConfigManager(path=cfg_path)

    mgr.ensure_context_layers_seeded()

    raw = mgr.read_raw()
    assert raw["llm"]["model"] == "my-model"
    assert "context_layers" in raw


def test_load_snapshot_reflects_seeded_import(cfg_path, monkeypatch):
    monkeypatch.setattr(
        "agent.env_detect.detect_agent_environment",
        lambda: _detection(canon_files=["a.md"], skills_dirs=["b"]),
    )
    mgr = ConfigManager(path=cfg_path)
    mgr.ensure_context_layers_seeded()

    snap = mgr.load_snapshot()
    assert snap.context_layers_import_canon == ("a.md",)
    assert snap.context_layers_import_skills == ("b",)
