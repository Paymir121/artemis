import dataclasses
import json

import agent.runner as runner
from config.manager import ConfigManager
from events.bus import EventBus
from events.event_types import ERROR_RECOVERY_ATTEMPT, REPAIR_ATTEMPT, SESSION_END


def _cfg(tmp_path, **overrides):
    snap = ConfigManager(path=tmp_path / "artemis_config.json").load_snapshot()
    return dataclasses.replace(snap, **overrides) if overrides else snap


def _project(tmp_path):
    root = tmp_path / "proj"
    root.mkdir()
    (root / "a.py").write_text("print(1)\n", encoding="utf-8")
    return root


def _final(files_written):
    return json.dumps({
        "type": "final",
        "data": {
            "summary": "done",
            "files_written": files_written, "memory_updates": {},
        },
    })


def _plan(steps=(), affected_files=None):
    data = {"steps": list(steps), "memory_update_needed": False}
    if affected_files is not None:
        data["affected_files"] = affected_files
    return json.dumps({"type": "plan", "data": data})


def test_plan_repair_recovers_from_invalid_plan(tmp_path, monkeypatch):
    root = _project(tmp_path)
    monkeypatch.setattr(runner, "get_model_info", lambda *a, **kw: None)

    # Valid JSON + type=="plan" (passes the pre-existing _plan_parseable
    # heuristic) but fails schema validation — unknown action.
    bad_plan = _plan(steps=[{"action": "BOGUS", "path": "x"}])
    responses = iter([bad_plan, _plan(), _final([])])
    monkeypatch.setattr(runner, "chat", lambda *a, **kw: next(responses))

    events = []
    bus = EventBus(on_post=events.append)

    assert runner.run_agent("do nothing", root, _cfg(tmp_path), bus) is True

    repairs = [e for e in events if e.kind == REPAIR_ATTEMPT]
    assert len(repairs) == 1
    assert repairs[0].data["response_type"] == "plan"
    assert repairs[0].data["attempt"] == 1
    assert repairs[0].data["max_attempts"] == 1
    assert repairs[0].data["reason"]  # non-empty validator text
    assert any(e.kind == SESSION_END for e in events)


def test_final_repair_recovers_from_invalid_final(tmp_path, monkeypatch):
    root = _project(tmp_path)
    monkeypatch.setattr(runner, "get_model_info", lambda *a, **kw: None)

    responses = iter([_plan(), _final(["ghost.txt"]), _final([])])
    monkeypatch.setattr(runner, "chat", lambda *a, **kw: next(responses))

    events = []
    bus = EventBus(on_post=events.append)

    assert runner.run_agent("do nothing", root, _cfg(tmp_path), bus) is True

    repairs = [e for e in events if e.kind == REPAIR_ATTEMPT]
    assert len(repairs) == 1
    assert repairs[0].data["response_type"] == "final"


def test_plan_repair_is_bounded_not_a_retry_storm(tmp_path, monkeypatch):
    root = _project(tmp_path)
    monkeypatch.setattr(runner, "get_model_info", lambda *a, **kw: None)

    bad_plan = _plan(steps=[{"action": "BOGUS", "path": "x"}])
    calls = {"n": 0}

    def _always_bad(*a, **kw):
        calls["n"] += 1
        return bad_plan

    monkeypatch.setattr(runner, "chat", _always_bad)

    events = []
    bus = EventBus(on_post=events.append)

    result = runner.run_agent("do nothing", root, _cfg(tmp_path, repair_retries=1), bus)

    assert result is False
    assert calls["n"] == 2  # 1 initial + exactly 1 repair attempt — bounded
    assert len([e for e in events if e.kind == REPAIR_ATTEMPT]) == 1


def test_error_recovery_retries_after_execution_failure(tmp_path, monkeypatch):
    root = _project(tmp_path)
    monkeypatch.setattr(runner, "get_model_info", lambda *a, **kw: None)

    # Real WRITE failure (not a sandbox escape — those only skip now).
    from core.dispatch_result import DispatchResult
    monkeypatch.setattr(
        "tools.registry.write_file",
        lambda *a, **k: DispatchResult(content="disk full", was_truncated=False, ok=False),
    )

    bad_write = _plan(
        steps=[{"action": "WRITE", "path": "a.py", "content": "x"}],
        affected_files=["a.py"],
    )
    give_up = _plan(steps=[])  # recovery response: nothing more to try
    responses = iter([bad_write, give_up, _final([])])
    monkeypatch.setattr(runner, "chat", lambda *a, **kw: next(responses))

    events = []
    bus = EventBus(on_post=events.append)

    assert runner.run_agent("write file", root, _cfg(tmp_path), bus) is True

    recoveries = [e for e in events if e.kind == ERROR_RECOVERY_ATTEMPT]
    assert len(recoveries) == 1
    assert recoveries[0].data["action"] == "WRITE"
    assert recoveries[0].data["attempt"] == 1
    assert recoveries[0].data["reason"]
    assert any(e.kind == SESSION_END for e in events)


def test_error_recovery_is_bounded_not_a_retry_storm(tmp_path, monkeypatch):
    root = _project(tmp_path)
    monkeypatch.setattr(runner, "get_model_info", lambda *a, **kw: None)

    from core.dispatch_result import DispatchResult
    monkeypatch.setattr(
        "tools.registry.write_file",
        lambda *a, **k: DispatchResult(content="disk full", was_truncated=False, ok=False),
    )

    bad_write = _plan(
        steps=[{"action": "WRITE", "path": "a.py", "content": "x"}],
        affected_files=["a.py"],
    )
    calls = {"n": 0}

    def _always_bad(*a, **kw):
        calls["n"] += 1
        return bad_write

    monkeypatch.setattr(runner, "chat", _always_bad)

    events = []
    bus = EventBus(on_post=events.append)

    result = runner.run_agent(
        "write file", root, _cfg(tmp_path, error_recovery_retries=1), bus,
    )

    assert result is False
    assert calls["n"] == 2  # 1 initial plan + exactly 1 recovery attempt — bounded
    assert len([e for e in events if e.kind == ERROR_RECOVERY_ATTEMPT]) == 1
