import dataclasses
import json
import threading
import time

import agent.runner as runner
from config.manager import ConfigManager
from events.bus import EventBus
from events.event_types import APPROVAL_REQUESTED, SESSION_END, TOOL_CALL
from orchestrator.orchestrator import ApprovalGate


def _cfg(tmp_path, **overrides):
    snap = ConfigManager(path=tmp_path / "artemis_config.json").load_snapshot()
    return dataclasses.replace(snap, **overrides) if overrides else snap


def _project(tmp_path):
    root = tmp_path / "proj"
    root.mkdir()
    (root / "a.py").write_text("print(1)\n", encoding="utf-8")
    return root


def _plan(steps=(), affected_files=None, summary=None):
    data = {"steps": list(steps), "memory_update_needed": False}
    if affected_files is not None:
        data["affected_files"] = affected_files
    if summary is not None:
        data["summary"] = summary
    return json.dumps({"type": "plan", "data": data})


def _final(files_written):
    return json.dumps({
        "type": "final",
        "data": {
            "summary": "done",
            "files_written": files_written, "memory_updates": {},
        },
    })


def _decide_soon(gate: ApprovalGate, decision: str) -> None:
    def _run():
        deadline = time.monotonic() + 2
        while gate.pending is None and time.monotonic() < deadline:
            time.sleep(0.01)
        gate.decide(decision)
    threading.Thread(target=_run, daemon=True).start()


def test_plan_mode_proceeds_after_approval(tmp_path, monkeypatch):
    root = _project(tmp_path)
    monkeypatch.setattr(runner, "get_model_info", lambda *a, **kw: None)

    responses = iter([
        _plan([{"action": "WRITE", "path": "b.py", "content": "print(2)"}], affected_files=["b.py"]),
        _final(["b.py"]),
    ])
    monkeypatch.setattr(runner, "chat", lambda *a, **kw: next(responses))

    events = []
    bus = EventBus(on_post=events.append)
    gate = ApprovalGate("plan")
    _decide_soon(gate, "approved")

    result = runner.run_agent("write b.py", root, _cfg(tmp_path), bus, approval_gate=gate)

    assert result is True
    assert (root / "b.py").read_text(encoding="utf-8") == "print(2)"
    assert any(e.kind == SESSION_END for e in events)
    requested = [e for e in events if e.kind == APPROVAL_REQUESTED]
    assert len(requested) == 1
    assert requested[0].data["kind"] == "plan"
    assert requested[0].data["affected_files"] == ["b.py"]


def test_plan_mode_rejection_stops_before_any_step_executes(tmp_path, monkeypatch):
    root = _project(tmp_path)
    monkeypatch.setattr(runner, "get_model_info", lambda *a, **kw: None)

    plan_raw = _plan([{"action": "WRITE", "path": "b.py", "content": "print(2)"}], affected_files=["b.py"])
    monkeypatch.setattr(runner, "chat", lambda *a, **kw: plan_raw)

    events = []
    bus = EventBus(on_post=events.append)
    gate = ApprovalGate("plan")
    _decide_soon(gate, "rejected")

    result = runner.run_agent("write b.py", root, _cfg(tmp_path), bus, approval_gate=gate)

    assert result is False
    assert not (root / "b.py").exists()
    assert not any(e.kind == SESSION_END for e in events)


def test_manual_mode_gates_write_step_end_to_end(tmp_path, monkeypatch):
    root = _project(tmp_path)
    monkeypatch.setattr(runner, "get_model_info", lambda *a, **kw: None)

    responses = iter([
        _plan([{"action": "WRITE", "path": "b.py", "content": "print(2)"}], affected_files=["b.py"]),
        _final(["b.py"]),
    ])
    monkeypatch.setattr(runner, "chat", lambda *a, **kw: next(responses))

    events = []
    bus = EventBus(on_post=events.append)
    gate = ApprovalGate("manual")
    _decide_soon(gate, "approved")

    result = runner.run_agent("write b.py", root, _cfg(tmp_path), bus, approval_gate=gate)

    assert result is True
    assert (root / "b.py").read_text(encoding="utf-8") == "print(2)"
    requested = [e for e in events if e.kind == APPROVAL_REQUESTED]
    assert len(requested) == 1
    assert requested[0].data["kind"] == "step"
    assert requested[0].data["action"] == "WRITE"


def test_plan_mode_read_then_proposal_is_gated(tmp_path, monkeypatch):
    root = _project(tmp_path)
    monkeypatch.setattr(runner, "get_model_info", lambda *a, **kw: None)

    calls = []

    def fake_chat(messages, **kw):
        calls.append(messages[0]["content"] if messages else "")
        n = len(calls)
        if n == 1:
            return _plan([{"action": "READ", "path": "a.py"}])
        if n == 2:
            assert "FORBIDDEN: READ" in messages[1]["content"]
            return _plan(summary="Изолировать шаги сессии транзакцией в sessions/manager.py.")
        return _final([])

    monkeypatch.setattr(runner, "chat", fake_chat)

    events = []
    bus = EventBus(on_post=events.append)
    gate = ApprovalGate("plan")
    _decide_soon(gate, "approved")

    result = runner.run_agent("what is a.py?", root, _cfg(tmp_path), bus, approval_gate=gate)

    assert result is True
    assert len(calls) == 3
    requested = [e for e in events if e.kind == APPROVAL_REQUESTED]
    assert len(requested) == 1
    assert requested[0].data["kind"] == "plan"
    assert "транзакцией" in requested[0].data["summary"]
    assert requested[0].data["steps"] == []


def test_plan_mode_strips_read_from_change_plan_and_retries(tmp_path, monkeypatch):
    root = _project(tmp_path)
    (root / "secret.py").write_text("secret\n", encoding="utf-8")
    monkeypatch.setattr(runner, "get_model_info", lambda *a, **kw: None)

    calls = {"n": 0}

    def fake_chat(messages, **kw):
        calls["n"] += 1
        n = calls["n"]
        if n == 1:
            return _plan([{"action": "READ", "path": "a.py"}])
        if n == 2:
            return _plan([{"action": "READ", "path": "secret.py"}])
        if n == 3:
            assert "only READ files again" in messages[1]["content"]
            return _plan(summary="Не трогать secret.py; поправить a.py.")
        return _final([])

    monkeypatch.setattr(runner, "chat", fake_chat)

    events = []
    bus = EventBus(on_post=events.append)
    gate = ApprovalGate("plan")
    _decide_soon(gate, "approved")

    result = runner.run_agent("предложи как это исправить", root, _cfg(tmp_path), bus, approval_gate=gate)

    assert result is True
    assert calls["n"] == 4
    paths = [e.data.get("path") for e in events if e.kind == TOOL_CALL]
    assert "secret.py" not in paths
    requested = [e for e in events if e.kind == APPROVAL_REQUESTED]
    assert len(requested) == 1
    assert "поправить a.py" in requested[0].data["summary"]


def test_plan_mode_replans_after_read_then_gates_writes(tmp_path, monkeypatch):
    root = _project(tmp_path)
    monkeypatch.setattr(runner, "get_model_info", lambda *a, **kw: None)

    responses = iter([
        _plan([{"action": "READ", "path": "a.py"}]),
        _plan([{"action": "WRITE", "path": "b.py", "content": "print(2)"}], affected_files=["b.py"]),
        _final(["b.py"]),
    ])
    monkeypatch.setattr(runner, "chat", lambda *a, **kw: next(responses))

    events = []
    bus = EventBus(on_post=events.append)
    gate = ApprovalGate("plan")
    _decide_soon(gate, "approved")

    result = runner.run_agent("предложи как это исправить", root, _cfg(tmp_path), bus, approval_gate=gate)

    assert result is True
    assert (root / "b.py").read_text(encoding="utf-8") == "print(2)"
    requested = [e for e in events if e.kind == APPROVAL_REQUESTED]
    assert len(requested) == 1
    assert requested[0].data["kind"] == "plan"
    assert requested[0].data["affected_files"] == ["b.py"]
    assert [s["action"] for s in requested[0].data["steps"]] == ["WRITE"]


def test_auto_mode_does_not_replan_after_read(tmp_path, monkeypatch):
    root = _project(tmp_path)
    monkeypatch.setattr(runner, "get_model_info", lambda *a, **kw: None)

    calls = {"n": 0}

    def fake_chat(messages, **kw):
        calls["n"] += 1
        if calls["n"] == 1:
            return _plan([{"action": "READ", "path": "a.py"}])
        return _final([])

    monkeypatch.setattr(runner, "chat", fake_chat)

    result = runner.run_agent("what is a.py?", root, _cfg(tmp_path), EventBus())

    assert result is True
    assert calls["n"] == 2


def test_plan_helpers_classify_research_vs_mutating():
    read_only = _plan([{"action": "READ", "path": "a.py"}])
    empty = _plan()
    write = _plan([{"action": "WRITE", "path": "b.py", "content": "x"}], affected_files=["b.py"])
    assert runner._plan_is_research_only(read_only) is True
    assert runner._plan_is_mutating(read_only) is False
    assert runner._plan_is_research_only(empty) is False
    assert runner._plan_is_mutating(empty) is False
    assert runner._plan_is_mutating(write) is True
    assert runner._plan_is_research_only(write) is False
    dropped = runner._drop_research_steps(
        _plan([{"action": "READ", "path": "a.py"}], summary="Fix a.py")
    )
    assert runner._plan_is_mutating(dropped) is False
    assert runner._plan_summary(dropped) == "Fix a.py"
    assert runner._is_reviewable_proposal(dropped) is True
