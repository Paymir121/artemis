import pytest
from fastapi import HTTPException

import api.server as server
from orchestrator.orchestrator import ApprovalGate


@pytest.fixture(autouse=True)
def _reset_run_state():
    yield
    server._current_run.reset()


async def test_approve_returns_409_when_nothing_pending():
    server._current_run.approval_gate = None
    with pytest.raises(HTTPException) as exc:
        await server.approve_run()
    assert exc.value.status_code == 409


async def test_reject_returns_409_when_nothing_pending():
    server._current_run.approval_gate = ApprovalGate("plan")  # no pending request
    with pytest.raises(HTTPException) as exc:
        await server.reject_run()
    assert exc.value.status_code == 409


async def test_approve_resolves_pending_gate():
    gate = ApprovalGate("plan")
    gate.pending = {"kind": "plan", "steps": []}
    server._current_run.approval_gate = gate

    result = await server.approve_run()

    assert result == {"ok": True}
    assert gate.last_decision == "approved"


async def test_reject_resolves_pending_gate():
    gate = ApprovalGate("manual")
    gate.pending = {"kind": "step", "action": "WRITE", "path": "a.py"}
    server._current_run.approval_gate = gate

    result = await server.reject_run()

    assert result == {"ok": True}
    assert gate.last_decision == "rejected"
