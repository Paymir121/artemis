import threading

import pytest
from fastapi import HTTPException

import api.server as server


@pytest.fixture(autouse=True)
def _reset_run_state():
    yield
    server._run_state["status"] = "idle"
    server._run_state["_cancel_event"] = None


async def test_delete_run_returns_409_when_idle():
    server._run_state["status"] = "idle"
    with pytest.raises(HTTPException) as exc:
        await server.delete_run()
    assert exc.value.status_code == 409


async def test_delete_run_sets_cancel_event_when_running():
    event = threading.Event()
    server._run_state["status"] = "running"
    server._run_state["_cancel_event"] = event

    result = await server.delete_run()

    assert event.is_set()
    assert result == {"status": "cancelling"}


async def test_delete_run_noop_if_no_cancel_event_stored():
    # Defensive: should not raise even if _cancel_event was never set.
    server._run_state["status"] = "running"
    server._run_state["_cancel_event"] = None

    result = await server.delete_run()

    assert result == {"status": "cancelling"}
