import dataclasses

from agent.runner import _rejected_response_format, _supports_structured_output
from config.manager import ConfigManager
from llm.client import ModelInfo


def _cfg(tmp_path, **overrides):
    snap = ConfigManager(path=tmp_path / "config.json").load_snapshot()
    return dataclasses.replace(snap, **overrides)


def test_disabled_by_flag_returns_false_even_with_capability(tmp_path):
    cfg = _cfg(tmp_path, use_structured_output=False)
    info = ModelInfo(id="m", capabilities=["structured_output"])
    assert _supports_structured_output(cfg, info) is False


def test_enabled_but_no_model_info_returns_false(tmp_path):
    cfg = _cfg(tmp_path, use_structured_output=True)
    assert _supports_structured_output(cfg, None) is False


def test_enabled_but_no_matching_capability_returns_false(tmp_path):
    cfg = _cfg(tmp_path, use_structured_output=True)
    info = ModelInfo(id="m", capabilities=["tools"])
    assert _supports_structured_output(cfg, info) is False


def test_enabled_with_matching_capability_returns_true(tmp_path):
    cfg = _cfg(tmp_path, use_structured_output=True)
    info = ModelInfo(id="m", capabilities=["json_schema"])
    assert _supports_structured_output(cfg, info) is True


def test_rejected_response_format_detects_keyword():
    assert _rejected_response_format("LM Studio HTTP 400: response_format not supported")
    assert _rejected_response_format("unsupported json_schema field")


def test_rejected_response_format_ignores_unrelated_errors():
    assert not _rejected_response_format("connection refused")
    assert not _rejected_response_format("Response truncated (finish_reason=length)")
