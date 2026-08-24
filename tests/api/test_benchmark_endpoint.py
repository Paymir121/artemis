import pytest
from fastapi import HTTPException

import api.server as server
from config.manager import ConfigManager
from llm.client import LLMError


@pytest.fixture(autouse=True)
def _isolate(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "_config_mgr", ConfigManager(path=tmp_path / "config.json"))
    server._current_run["status"] = "idle"
    yield
    server._current_run["status"] = "idle"


def _ok_result(model: str = "qwen/qwen3.5-9b") -> dict:
    return {
        "model": model,
        "prompt_tokens": 20,
        "completion_tokens": 256,
        "reasoning_tokens": 0,
        "time_to_first_token_s": 2.4,
        "total_wall_s": 8.0,
        "generation_s": 5.6,
        "tokens_per_sec_wall": 32.0,
        "tokens_per_sec_gen": 45.7,
        "quantization": "Q8_0",
        "loaded_context_length": 32768,
        "architecture": "qwen35",
    }


async def test_benchmark_returns_speed_stats(monkeypatch):
    captured = {}

    def fake_bench(model, **kwargs):
        captured["model"] = model
        captured["kwargs"] = kwargs
        return _ok_result(model)

    monkeypatch.setattr(server, "benchmark_generation", fake_bench)

    result = await server.post_model_benchmark({"model": "qwen/qwen3.5-9b", "max_tokens": 256})

    assert result["tokens_per_sec_gen"] == 45.7
    assert result["time_to_first_token_s"] == 2.4
    assert captured["model"] == "qwen/qwen3.5-9b"
    assert captured["kwargs"]["max_tokens"] == 256
    assert captured["kwargs"]["enable_thinking"] is False


async def test_benchmark_uses_config_model_when_omitted(monkeypatch):
    captured = {}
    monkeypatch.setattr(
        server, "benchmark_generation",
        lambda model, **kw: captured.update(model=model) or _ok_result(model),
    )

    await server.post_model_benchmark({})
    assert captured["model"]


async def test_benchmark_rejects_during_active_run():
    server._current_run["status"] = "running"
    with pytest.raises(HTTPException) as exc:
        await server.post_model_benchmark({"model": "m"})
    assert exc.value.status_code == 409


async def test_benchmark_rejects_empty_model(monkeypatch):
    class Cfg:
        model = ""
        base_url = "http://localhost:1234/v1"
        temperature = 0.1
        timeout = 30
        enable_thinking = False

    monkeypatch.setattr(server._config_mgr, "load_snapshot", lambda: Cfg())
    with pytest.raises(HTTPException) as exc:
        await server.post_model_benchmark({"model": "  "})
    assert exc.value.status_code == 400


async def test_benchmark_rejects_bad_max_tokens():
    with pytest.raises(HTTPException) as exc:
        await server.post_model_benchmark({"model": "m", "max_tokens": "nope"})
    assert exc.value.status_code == 400


async def test_benchmark_maps_llm_error_to_502(monkeypatch):
    def boom(*a, **k):
        raise LLMError("LM Studio unreachable at http://localhost:1234/v1")

    monkeypatch.setattr(server, "benchmark_generation", boom)
    with pytest.raises(HTTPException) as exc:
        await server.post_model_benchmark({"model": "m"})
    assert exc.value.status_code == 502
    assert "unreachable" in str(exc.value.detail)
