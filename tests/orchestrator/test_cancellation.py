import json
import threading

import pytest

from core.context_budget import ContextBudget
from core.dispatch_result import DispatchResult
from events.event_types import RUN_CANCELLED, STEP_START
from memory.manager import MemoryManager
from orchestrator.orchestrator import Orchestrator


class FakeRegistry:
    def __init__(self, responses: dict):
        self._responses = responses
        self.calls: list[str] = []

    def dispatch(self, name, args, sandbox, stage, budget):
        self.calls.append(name)
        resp = self._responses[name]
        return resp.pop(0) if isinstance(resp, list) else resp


def _plan_raw(steps):
    return json.dumps({"type": "plan", "data": {"steps": steps, "memory_update_needed": False}})


@pytest.fixture
def orch_factory(tmp_root, sandbox, recording_bus):
    def _make(registry, cancel_event=None):
        memory = MemoryManager(memory_dir=tmp_root / ".artemis_memory", writable_files=["session.md"])
        return Orchestrator(
            registry=registry, memory=memory, bus=recording_bus, sandbox=sandbox,
            budget=ContextBudget(131072), project_root=tmp_root, cancel_event=cancel_event,
        )
    return _make


def test_pre_cancelled_run_executes_no_steps(orch_factory, recorded_events):
    event = threading.Event()
    event.set()
    registry = FakeRegistry({"read_file": DispatchResult(content="x", was_truncated=False, ok=True)})
    orch = orch_factory(registry, cancel_event=event)

    result = orch.run_plan(_plan_raw([{"action": "READ", "path": "a.py"}]))

    assert result is False
    assert orch._state == Orchestrator.CANCELLED
    assert registry.calls == []  # never even reached the tool dispatch
    assert any(e.kind == RUN_CANCELLED for e in recorded_events)
    assert not any(e.kind == STEP_START for e in recorded_events)


def test_cancellation_mid_plan_stops_before_next_step(orch_factory, recorded_events):
    event = threading.Event()
    registry = FakeRegistry({
        "read_file": [DispatchResult(content="x", was_truncated=False, ok=True)],
    })

    # set the event once the first step has run, simulating a cancel that
    # arrives while step 1 is executing
    real_dispatch = registry.dispatch

    def _dispatch_then_cancel(name, args, sandbox, stage, budget):
        result = real_dispatch(name, args, sandbox, stage, budget)
        event.set()
        return result

    registry.dispatch = _dispatch_then_cancel
    orch = orch_factory(registry, cancel_event=event)

    plan = _plan_raw([
        {"action": "READ", "path": "a.py"},
        {"action": "READ", "path": "b.py"},
    ])
    result = orch.run_plan(plan)

    assert result is False
    assert orch._state == Orchestrator.CANCELLED
    assert registry.calls == ["read_file"]  # second step never dispatched


def test_no_cancel_event_behaves_like_before(orch_factory, recorded_events):
    registry = FakeRegistry({"read_file": DispatchResult(content="x", was_truncated=False, ok=True)})
    orch = orch_factory(registry, cancel_event=None)

    assert orch.run_plan(_plan_raw([{"action": "READ", "path": "a.py"}])) is True
    assert orch._state == Orchestrator.EXECUTING
    assert not any(e.kind == RUN_CANCELLED for e in recorded_events)
