import json

import pytest

from core.context_budget import ContextBudget
from core.dispatch_result import DispatchResult
from memory.manager import MemoryManager
from orchestrator.orchestrator import Orchestrator


class FakeRegistry:
    def __init__(self, responses: dict):
        self._responses = responses
        self.calls: list[tuple[str, dict, str]] = []

    def dispatch(self, name, args, sandbox, stage, budget):
        self.calls.append((name, dict(args), stage))
        resp = self._responses[name]
        return resp.pop(0) if isinstance(resp, list) else resp


def _plan_raw(steps, affected_files):
    return json.dumps({"type": "plan", "data": {
        "steps": steps, "affected_files": affected_files, "memory_update_needed": False,
    }})


@pytest.fixture
def orch_factory(tmp_root, sandbox, recording_bus):
    def _make(registry) -> Orchestrator:
        memory = MemoryManager(memory_dir=tmp_root / ".artemis_memory", writable_files=["session.md"])
        return Orchestrator(
            registry=registry, memory=memory, bus=recording_bus, sandbox=sandbox,
            budget=ContextBudget(131072), project_root=tmp_root,
        )
    return _make


def _compile_ok(path: str) -> DispatchResult:
    return DispatchResult(
        content=json.dumps({"all_ok": True, "results": [{"path": path, "ok": True}]}),
        was_truncated=False, ok=True,
    )


def test_explicit_validate_step_is_excluded_from_final_sweep(orch_factory):
    registry = FakeRegistry({
        "write_file": DispatchResult(content="", was_truncated=False, ok=True),
        "compile_check": [_compile_ok("a.py"), _compile_ok("b.py")],
    })
    orch = orch_factory(registry)
    plan = _plan_raw(
        steps=[
            {"action": "WRITE", "path": "a.py", "content": "x"},
            {"action": "VALIDATE", "path": "a.py"},
            {"action": "WRITE", "path": "b.py", "content": "y"},
        ],
        affected_files=["a.py", "b.py"],
    )

    assert orch.run_plan(plan) is True

    compile_calls = [c for c in registry.calls if c[0] == "compile_check"]
    assert len(compile_calls) == 2  # one explicit VALIDATE step + one final sweep
    final_sweep_paths = compile_calls[-1][1]["paths"]
    assert final_sweep_paths == ["b.py"]  # a.py already checked — excluded


def test_final_sweep_skipped_when_everything_already_validated(orch_factory):
    registry = FakeRegistry({
        "write_file": DispatchResult(content="", was_truncated=False, ok=True),
        "compile_check": _compile_ok("a.py"),
    })
    orch = orch_factory(registry)
    plan = _plan_raw(
        steps=[
            {"action": "WRITE", "path": "a.py", "content": "x"},
            {"action": "VALIDATE", "path": "a.py"},
        ],
        affected_files=["a.py"],
    )

    assert orch.run_plan(plan) is True

    compile_calls = [c for c in registry.calls if c[0] == "compile_check"]
    assert len(compile_calls) == 1  # no redundant final sweep


def test_final_sweep_still_runs_for_unvalidated_py_files(orch_factory):
    registry = FakeRegistry({
        "write_file": DispatchResult(content="", was_truncated=False, ok=True),
        "compile_check": _compile_ok("a.py"),
    })
    orch = orch_factory(registry)
    plan = _plan_raw(
        steps=[{"action": "WRITE", "path": "a.py", "content": "x"}],  # no explicit VALIDATE
        affected_files=["a.py"],
    )

    assert orch.run_plan(plan) is True

    compile_calls = [c for c in registry.calls if c[0] == "compile_check"]
    assert len(compile_calls) == 1
    assert compile_calls[0][1]["paths"] == ["a.py"]
