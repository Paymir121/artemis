import json
import time
import urllib.error
import urllib.request

import pytest

from llm.client import LLMError, ModelInfo, benchmark_generation


class _FakeStream:
    def __init__(self, lines: list[bytes]):
        self._lines = lines

    def __iter__(self):
        return iter(self._lines)

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _sse(obj: dict) -> bytes:
    return f"data: {json.dumps(obj)}\n".encode("utf-8")


def _stream(content_parts: list[str], usage: dict | None = None, *, reasoning: bool = False) -> list[bytes]:
    lines = [_sse({"choices": [{"delta": {"role": "assistant"}}]})]
    key = "reasoning_content" if reasoning else "content"
    for part in content_parts:
        lines.append(_sse({"choices": [{"delta": {key: part}}]}))
    if usage is not None:
        lines.append(_sse({"choices": [], "usage": usage}))
    lines.append(b"data: [DONE]\n")
    return lines


def _patch_clock(monkeypatch, times: list[float]):
    it = iter(times)
    monkeypatch.setattr(time, "perf_counter", lambda: next(it))


def _patch_info(monkeypatch, info: ModelInfo | None = None):
    monkeypatch.setattr(
        "llm.client.get_model_info",
        lambda *a, **k: info if info is not None else ModelInfo(
            id="qwen/qwen3.5-9b",
            quantization="Q8_0",
            architecture="qwen35",
            loaded_context_length=32768,
        ),
    )


def test_benchmark_reports_speed_from_usage(monkeypatch):
    captured = {}
    usage = {
        "prompt_tokens": 20,
        "completion_tokens": 100,
        "completion_tokens_details": {"reasoning_tokens": 0},
    }

    def fake_urlopen(req, timeout=None):
        captured["url"] = req.full_url
        captured["body"] = json.loads(req.data)
        captured["timeout"] = timeout
        return _FakeStream(_stream(["Hello", " world"], usage))

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    _patch_clock(monkeypatch, [10.0, 12.5, 22.5])
    _patch_info(monkeypatch)

    result = benchmark_generation("qwen/qwen3.5-9b")

    assert captured["body"]["model"] == "qwen/qwen3.5-9b"
    assert captured["body"]["stream"] is True
    assert captured["body"]["reasoning_effort"] == "none"
    assert captured["body"]["stream_options"] == {"include_usage": True}
    assert captured["body"]["max_tokens"] == 256
    assert result["completion_tokens"] == 100
    assert result["prompt_tokens"] == 20
    assert result["time_to_first_token_s"] == 2.5
    assert result["total_wall_s"] == 12.5
    assert result["generation_s"] == 10.0
    assert result["tokens_per_sec_gen"] == 10.0
    assert result["tokens_per_sec_wall"] == 8.0
    assert result["quantization"] == "Q8_0"
    assert result["loaded_context_length"] == 32768


def test_benchmark_counts_reasoning_content(monkeypatch):
    def fake_urlopen(req, timeout=None):
        return _FakeStream(_stream(["Think"], usage={"completion_tokens": 40}, reasoning=True))

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    _patch_clock(monkeypatch, [1.0, 1.2, 2.2])
    _patch_info(monkeypatch, ModelInfo(id="m"))

    result = benchmark_generation("m")
    assert result["completion_tokens"] == 40
    assert result["tokens_per_sec_gen"] == 40.0


def test_benchmark_falls_back_to_chunk_count_without_usage(monkeypatch):
    def fake_urlopen(req, timeout=None):
        return _FakeStream(_stream(["a", "b", "c"], usage=None))

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    _patch_clock(monkeypatch, [0.0, 0.5, 1.5])
    _patch_info(monkeypatch, ModelInfo(id="m"))

    result = benchmark_generation("m")
    assert result["completion_tokens"] == 3
    assert result["tokens_per_sec_gen"] == 3.0


def test_benchmark_omits_reasoning_effort_when_thinking_enabled(monkeypatch):
    captured = {}

    def fake_urlopen(req, timeout=None):
        captured["body"] = json.loads(req.data)
        return _FakeStream(_stream(["ok"], {"completion_tokens": 8}))

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    _patch_clock(monkeypatch, [0.0, 0.1, 0.5])
    _patch_info(monkeypatch, ModelInfo(id="m"))

    benchmark_generation("m", enable_thinking=True)
    assert "reasoning_effort" not in captured["body"]


def test_benchmark_clamps_max_tokens(monkeypatch):
    captured = {}

    def fake_urlopen(req, timeout=None):
        captured["body"] = json.loads(req.data)
        return _FakeStream(_stream(["x"], {"completion_tokens": 1}))

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    _patch_clock(monkeypatch, [0.0, 0.1, 0.2])
    _patch_info(monkeypatch, ModelInfo(id="m"))

    benchmark_generation("m", max_tokens=10)
    assert captured["body"]["max_tokens"] == 64

    _patch_clock(monkeypatch, [0.0, 0.1, 0.2])
    benchmark_generation("m", max_tokens=9999)
    assert captured["body"]["max_tokens"] == 1024


def test_benchmark_rejects_empty_model():
    with pytest.raises(LLMError, match="No model specified"):
        benchmark_generation("  ")


def test_benchmark_raises_when_no_tokens(monkeypatch):
    def fake_urlopen(req, timeout=None):
        return _FakeStream([
            _sse({"choices": [{"delta": {"role": "assistant"}}]}),
            b"data: [DONE]\n",
        ])

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(time, "perf_counter", lambda: 1.0)

    with pytest.raises(LLMError, match="returned no tokens"):
        benchmark_generation("m")


def test_benchmark_http_error_includes_body(monkeypatch):
    def fake_urlopen(req, timeout=None):
        raise urllib.error.HTTPError(
            url="http://x", code=400, msg="Bad Request",
            hdrs=None, fp=__import__("io").BytesIO(b'{"error":"model not loaded"}'),
        )

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)

    with pytest.raises(LLMError, match="model not loaded"):
        benchmark_generation("m")


def test_benchmark_connection_error_says_unreachable(monkeypatch):
    def fake_urlopen(req, timeout=None):
        raise urllib.error.URLError("connection refused")

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)

    with pytest.raises(LLMError, match="unreachable"):
        benchmark_generation("m")
