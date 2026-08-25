import dataclasses
import threading

import pytest

import agent.runner as runner
from config.manager import ConfigManager
from events.bus import EventBus
from events.event_types import LLM_CALL_END, LLM_CALL_START, RUN_CANCELLED
from llm.client import LLMError


@pytest.fixture
def cfg(tmp_path):
    # Fresh defaults, isolated from the real repo config.json.
    return ConfigManager(path=tmp_path / "config.json").load_snapshot()


def test_successful_call_posts_one_start_end_pair(monkeypatch, cfg):
    monkeypatch.setattr(runner, "chat", lambda *a, **kw: '{"type": "plan"}')
    events = []
    bus = EventBus(on_post=events.append)

    result = runner._llm_with_retry([{"role": "user", "content": "hi"}], cfg, bus, "plan")

    assert result == '{"type": "plan"}'
    kinds = [e.kind for e in events]
    assert kinds == [LLM_CALL_START, LLM_CALL_END]
    assert events[0].data == {
        "phase": "plan", "model": cfg.model, "attempt": 1, "max_attempts": cfg.llm_retries,
    }
    assert events[1].data["ok"] is True
    assert events[1].data["phase"] == "plan"
    assert events[1].data["attempt"] == 1
    assert "duration_ms" in events[1].data


def test_retries_post_exactly_one_pair_per_attempt(monkeypatch, cfg):
    cfg = dataclasses.replace(cfg, llm_retries=3)
    calls = {"n": 0}

    def _flaky(*a, **kw):
        calls["n"] += 1
        raise LLMError("boom")

    monkeypatch.setattr(runner, "chat", _flaky)
    events = []
    bus = EventBus(on_post=events.append)

    result = runner._llm_with_retry([{"role": "user", "content": "hi"}], cfg, bus, "final")

    assert result is None
    assert calls["n"] == 3
    starts = [e for e in events if e.kind == LLM_CALL_START]
    ends   = [e for e in events if e.kind == LLM_CALL_END]
    assert len(starts) == 3
    assert len(ends) == 3
    assert [e.data["attempt"] for e in starts] == [1, 2, 3]
    assert all(e.data["ok"] is False for e in ends)
    assert all(e.data["error"] == "boom" for e in ends)


def test_finish_reason_length_does_not_retry(monkeypatch, cfg):
    calls = {"n": 0}

    def _too_long(*a, **kw):
        calls["n"] += 1
        raise LLMError("Response truncated (finish_reason=length) — context window too small")

    monkeypatch.setattr(runner, "chat", _too_long)
    events = []
    bus = EventBus(on_post=events.append)

    result = runner._llm_with_retry([{"role": "user", "content": "hi"}], cfg, bus, "plan")

    assert result is None
    assert calls["n"] == 1  # matches existing "retrying won't help" behavior
    ends = [e for e in events if e.kind == LLM_CALL_END]
    assert len(ends) == 1
    assert ends[0].data["ok"] is False


def test_n_keep_overflow_does_not_retry(monkeypatch, cfg):
    calls = {"n": 0}

    def _overflow(*a, **kw):
        calls["n"] += 1
        raise LLMError(
            'LM Studio HTTP 400: {"error":"The number of tokens to keep from the '
            'initial prompt is greater than the context length (n_keep: 16032>= n_ctx: 15104)."}'
        )

    monkeypatch.setattr(runner, "chat", _overflow)
    events = []
    bus = EventBus(on_post=events.append)

    result = runner._llm_with_retry([{"role": "user", "content": "hi"}], cfg, bus, "plan")

    assert result is None
    assert calls["n"] == 1
    ends = [e for e in events if e.kind == LLM_CALL_END]
    assert len(ends) == 1


def test_pre_cancelled_event_skips_the_call_entirely(monkeypatch, cfg):
    calls = {"n": 0}
    monkeypatch.setattr(runner, "chat", lambda *a, **kw: calls.__setitem__("n", calls["n"] + 1) or "ok")
    events = []
    bus = EventBus(on_post=events.append)
    cancel_event = threading.Event()
    cancel_event.set()

    result = runner._llm_with_retry(
        [{"role": "user", "content": "hi"}], cfg, bus, "plan", cancel_event,
    )

    assert result is None
    assert calls["n"] == 0  # chat() never called
    assert [e.kind for e in events] == [RUN_CANCELLED]


def test_resolve_model_auto_mode_posts_classify_phase(monkeypatch, cfg):
    cfg = dataclasses.replace(cfg, routing_mode="auto", routing_easy="easy-model")
    monkeypatch.setattr(runner, "chat", lambda *a, **kw: "easy")
    events = []
    bus = EventBus(on_post=events.append)

    chosen = runner._resolve_model("fix a typo", cfg, bus)

    assert chosen == "easy-model"
    starts = [e for e in events if e.kind == LLM_CALL_START]
    assert len(starts) == 1
    assert starts[0].data["phase"] == "classify"
