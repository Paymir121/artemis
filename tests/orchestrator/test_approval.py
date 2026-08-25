import json
import threading
import time

import pytest

from core.context_budget import ContextBudget
from core.dispatch_result import DispatchResult
from events.event_types import APPROVAL_REQUESTED, EXEC_STEP_FAILED, RUN_REJECTED, STEP_START
from orchestrator.orchestrator import ApprovalGate, Orchestrator
from tests.conftest import make_session_memory


class FakeRegistry:
    def __init__(self, responses: dict):
        self._responses = responses
        self.calls: list[str] = []

    def dispatch(self, name, args, sandbox, stage, budget):
        self.calls.append(name)
        resp = self._responses[name]
        return resp.pop(0) if isinstance(resp, list) else resp


def _plan_raw(steps, affected_files=None):
    data = {"steps": steps, "memory_update_needed": False}
    if affected_files is not None:
        data["affected_files"] = affected_files
    return json.dumps({"type": "plan", "data": data})


def _decide_soon(gate: ApprovalGate, decision: str, delay: float = 0.05) -> None:
    """Simulate the user clicking approve/reject a moment after the request
    is posted — mirrors api/server.py's /run/approve /run/reject handlers
    calling gate.decide() from a different thread than the one blocked in
    request()."""
    def _run():
        # Wait until something is actually pending, so this never races ahead
        # of bus.post(APPROVAL_REQUESTED) inside request().
        deadline = time.monotonic() + 2
        while gate.pending is None and time.monotonic() < deadline:
            time.sleep(0.01)
        time.sleep(delay)
        gate.decide(decision)
    threading.Thread(target=_run, daemon=True).start()


# ── ApprovalGate unit tests ─────────────────────────────────────────────────

def test_auto_mode_never_blocks(recording_bus, recorded_events):
    gate = ApprovalGate("auto")
    assert gate.request("plan", {}, None, recording_bus) is True
    assert gate.request("step", {"action": "WRITE"}, None, recording_bus) is True
    assert not any(e.kind == APPROVAL_REQUESTED for e in recorded_events)


def test_plan_mode_gates_plan_not_step(recording_bus, recorded_events):
    gate = ApprovalGate("plan")
    assert gate.request("step", {"action": "WRITE"}, None, recording_bus) is True

    _decide_soon(gate, "approved")
    assert gate.request("plan", {"steps": []}, None, recording_bus) is True
    assert any(e.kind == APPROVAL_REQUESTED for e in recorded_events)


def test_manual_mode_gates_step_not_plan(recording_bus, recorded_events):
    gate = ApprovalGate("manual")
    assert gate.request("plan", {"steps": []}, None, recording_bus) is True

    _decide_soon(gate, "approved")
    assert gate.request("step", {"action": "WRITE"}, None, recording_bus) is True


def test_rejected_decision_returns_false(recording_bus):
    gate = ApprovalGate("plan")
    _decide_soon(gate, "rejected")
    assert gate.request("plan", {"steps": []}, None, recording_bus) is False


def test_cancel_event_unblocks_and_returns_false(recording_bus):
    gate = ApprovalGate("plan")
    cancel_event = threading.Event()

    def _cancel_soon():
        time.sleep(0.05)
        cancel_event.set()
    threading.Thread(target=_cancel_soon, daemon=True).start()

    assert gate.request("plan", {"steps": []}, cancel_event, recording_bus) is False
    assert gate.pending is None


def test_decide_returns_false_when_nothing_pending():
    gate = ApprovalGate("plan")
    assert gate.decide("approved") is False


# ── Orchestrator integration ────────────────────────────────────────────────

@pytest.fixture
def orch_factory(tmp_root, sandbox, recording_bus):
    def _make(registry, approval_gate=None):
        return Orchestrator(
            registry=registry, memory=make_session_memory(tmp_root), bus=recording_bus, sandbox=sandbox,
            budget=ContextBudget(131072), project_root=tmp_root, approval_gate=approval_gate,
        )
    return _make


def test_manual_mode_gates_write_step_and_proceeds_on_approval(orch_factory, recorded_events):
    registry = FakeRegistry({
        "write_file": DispatchResult(content="", was_truncated=False, ok=True),
        "compile_check": DispatchResult(
            content=json.dumps({"all_ok": True, "results": [{"path": "a.py", "ok": True}]}),
            was_truncated=False, ok=True,
        ),
    })
    gate = ApprovalGate("manual")
    orch = orch_factory(registry, approval_gate=gate)
    plan = _plan_raw([{"action": "WRITE", "path": "a.py", "content": "print(1)"}], affected_files=["a.py"])

    _decide_soon(gate, "approved")
    assert orch.run_plan(plan) is True
    assert orch.state == Orchestrator.EXECUTING
    assert orch.written == ["a.py"]
    assert registry.calls == ["write_file", "compile_check"]
    assert any(e.kind == APPROVAL_REQUESTED for e in recorded_events)


def test_manual_mode_rejection_stops_run_without_dispatch(orch_factory, recorded_events):
    registry = FakeRegistry({"write_file": DispatchResult(content="", was_truncated=False, ok=True)})
    gate = ApprovalGate("manual")
    orch = orch_factory(registry, approval_gate=gate)
    plan = _plan_raw([{"action": "WRITE", "path": "a.py", "content": "print(1)"}], affected_files=["a.py"])

    _decide_soon(gate, "rejected")
    assert orch.run_plan(plan) is False
    assert orch.state == Orchestrator.REJECTED
    assert registry.calls == []  # write_file never dispatched
    rejected = [e for e in recorded_events if e.kind == RUN_REJECTED]
    assert len(rejected) == 1
    assert rejected[0].data["action"] == "WRITE"
    assert not any(e.kind == EXEC_STEP_FAILED for e in recorded_events)


def test_manual_mode_does_not_gate_read_or_validate(orch_factory, recorded_events):
    registry = FakeRegistry({
        "read_file": DispatchResult(content="print(1)", was_truncated=False, ok=True),
    })
    gate = ApprovalGate("manual")
    orch = orch_factory(registry, approval_gate=gate)
    plan = _plan_raw([{"action": "READ", "path": "a.py"}])

    # No _decide_soon — if READ were (incorrectly) gated, this would hang and
    # the test would time out instead of failing fast.
    assert orch.run_plan(plan) is True
    assert not any(e.kind == APPROVAL_REQUESTED for e in recorded_events)
    assert any(e.kind == STEP_START for e in recorded_events)


def test_plan_mode_does_not_gate_individual_steps(orch_factory, recorded_events):
    """Plan-level gating (cfg.execution_mode == "plan") happens once in
    agent/runner.py before Orchestrator.run_plan() is ever called — the
    Orchestrator itself must not also pause per-step in this mode."""
    registry = FakeRegistry({
        "write_file": DispatchResult(content="", was_truncated=False, ok=True),
        "compile_check": DispatchResult(
            content=json.dumps({"all_ok": True, "results": [{"path": "a.py", "ok": True}]}),
            was_truncated=False, ok=True,
        ),
    })
    gate = ApprovalGate("plan")
    orch = orch_factory(registry, approval_gate=gate)
    plan = _plan_raw([{"action": "WRITE", "path": "a.py", "content": "print(1)"}], affected_files=["a.py"])

    assert orch.run_plan(plan) is True
    assert not any(e.kind == APPROVAL_REQUESTED for e in recorded_events)
