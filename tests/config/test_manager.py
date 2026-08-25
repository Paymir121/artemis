import json
from pathlib import Path

import pytest

from config.manager import ConfigError, ConfigManager


@pytest.fixture
def cfg_path(tmp_path: Path) -> Path:
    return tmp_path / "config.json"


def test_load_snapshot_defaults_when_file_missing(cfg_path: Path):
    mgr = ConfigManager(path=cfg_path)
    snap = mgr.load_snapshot()
    assert snap.api_port == 8000
    assert snap.temperature == 0.1
    assert snap.llm_retries == 3
    assert snap.routing_mode == "manual"
    assert snap.work_dir == ""
    assert snap.max_bytes == 131072
    assert snap.max_context_bytes == 7000


def test_load_snapshot_merges_partial_overrides(cfg_path: Path):
    cfg_path.write_text(json.dumps({"llm": {"temperature": 0.7}, "api": {"port": 9001}}), encoding="utf-8")
    mgr = ConfigManager(path=cfg_path)
    snap = mgr.load_snapshot()
    assert snap.temperature == 0.7
    assert snap.api_port == 9001
    # untouched defaults survive the merge
    assert snap.llm_retries == 3


def test_load_snapshot_missing_file_falls_back_to_defaults(cfg_path: Path):
    assert not cfg_path.exists()
    mgr = ConfigManager(path=cfg_path)
    snap = mgr.load_snapshot()
    assert snap.model  # non-empty default model string


def test_load_snapshot_corrupt_json_falls_back_to_defaults(cfg_path: Path):
    cfg_path.write_text("{not valid json", encoding="utf-8")
    mgr = ConfigManager(path=cfg_path)
    snap = mgr.load_snapshot()
    assert snap.api_port == 8000  # did not raise — falls back to defaults


def test_load_snapshot_corrupt_json_logs_a_warning(cfg_path: Path, monkeypatch):
    cfg_path.write_text("{not valid json", encoding="utf-8")
    warnings = []
    monkeypatch.setattr("config.manager.py_logger.warning", lambda msg, *a, **kw: warnings.append(msg))

    ConfigManager(path=cfg_path).load_snapshot()

    assert len(warnings) == 1
    assert str(cfg_path) in warnings[0]


def test_load_snapshot_raises_config_error_with_field_attribution(cfg_path: Path):
    cfg_path.write_text(json.dumps({"llm": {"temperature": "hot"}}), encoding="utf-8")
    mgr = ConfigManager(path=cfg_path)

    with pytest.raises(ConfigError, match=r"config\.llm\.temperature"):
        mgr.load_snapshot()


def test_config_error_is_a_value_error_for_backward_compatibility(cfg_path: Path):
    cfg_path.write_text(json.dumps({"api": {"port": "not-a-number"}}), encoding="utf-8")
    mgr = ConfigManager(path=cfg_path)

    with pytest.raises(ValueError):  # existing `except ValueError` call sites keep working
        mgr.load_snapshot()


def test_load_snapshot_non_dict_section_raises_config_error(cfg_path: Path):
    cfg_path.write_text(json.dumps({"llm": "oops"}), encoding="utf-8")
    mgr = ConfigManager(path=cfg_path)

    with pytest.raises(ConfigError, match=r"config\.llm"):
        mgr.load_snapshot()


def test_renamed_fields_read_from_unchanged_json_keys(cfg_path: Path):
    cfg_path.write_text(
        json.dumps({"context": {"max_bytes": 2048, "max_context_bytes": 500}}),
        encoding="utf-8",
    )
    snap = ConfigManager(path=cfg_path).load_snapshot()
    assert snap.max_bytes == 2048
    assert snap.max_context_bytes == 500


def test_write_raw_rejects_unknown_top_level_key(cfg_path: Path):
    mgr = ConfigManager(path=cfg_path)
    with pytest.raises(ValueError, match="Unknown config sections"):
        mgr.write_raw({"bogus_section": {}})


def test_write_raw_rejects_non_dict(cfg_path: Path):
    mgr = ConfigManager(path=cfg_path)
    with pytest.raises(ValueError, match="must be a JSON object"):
        mgr.write_raw(["not", "a", "dict"])


def test_write_raw_then_read_raw_roundtrip(cfg_path: Path):
    mgr = ConfigManager(path=cfg_path)
    mgr.write_raw({"llm": {"model": "custom-model"}})
    raw = mgr.read_raw()
    assert raw["llm"]["model"] == "custom-model"
    # defaults for untouched fields still present
    assert raw["api"]["port"] == 8000


def test_write_raw_is_atomic_no_tmp_file_left(cfg_path: Path):
    mgr = ConfigManager(path=cfg_path)
    mgr.write_raw({"work_dir": "C:\\some\\project"})
    assert cfg_path.exists()
    assert not cfg_path.with_suffix(".json.tmp").exists()


def test_write_raw_rejects_bad_nested_type_before_persisting(cfg_path: Path):
    mgr = ConfigManager(path=cfg_path)
    mgr.write_raw({"llm": {"model": "good-model"}})  # baseline valid write

    with pytest.raises(ConfigError, match=r"config\.api\.port"):
        mgr.write_raw({"api": {"port": "not-a-number"}})

    # rejected write must not have touched the file — previous content survives
    raw = mgr.read_raw()
    assert raw["llm"]["model"] == "good-model"
    assert not cfg_path.with_suffix(".json.tmp").exists()


def test_write_raw_rejects_non_dict_section(cfg_path: Path):
    mgr = ConfigManager(path=cfg_path)
    with pytest.raises(ConfigError, match=r"config\.mcp"):
        mgr.write_raw({"mcp": "oops"})


def test_mcp_servers_include_builtin_artemis_kb(cfg_path: Path):
    mgr = ConfigManager(path=cfg_path)
    snap = mgr.load_snapshot()
    names = {s["name"] for s in snap.mcp_servers}
    assert "artemis-kb" in names
    assert "artemis-web" in names


def test_mcp_timeout_defaults(cfg_path: Path):
    mgr = ConfigManager(path=cfg_path)
    snap = mgr.load_snapshot()
    assert snap.mcp_init_timeout_seconds == 10
    assert snap.mcp_call_timeout_seconds == 30


def test_mcp_timeout_overrides(cfg_path: Path):
    cfg_path.write_text(
        json.dumps({"mcp": {"init_timeout_seconds": 3, "call_timeout_seconds": 15}}),
        encoding="utf-8",
    )
    mgr = ConfigManager(path=cfg_path)
    snap = mgr.load_snapshot()
    assert snap.mcp_init_timeout_seconds == 3
    assert snap.mcp_call_timeout_seconds == 15
