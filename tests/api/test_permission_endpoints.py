import threading

import pytest
from fastapi import HTTPException

import api.server as server
from api.run_service import PENDING_PERMISSIONS, PERMISSION_DECISIONS


@pytest.fixture(autouse=True)
def _reset_permission_state():
    yield
    PENDING_PERMISSIONS.clear()
    PERMISSION_DECISIONS.clear()
    server._current_run.reset()


async def test_permission_allow_session_sets_event():
    event = threading.Event()
    PENDING_PERMISSIONS["abc"] = event

    result = await server.post_permission("abc", {"decision": "allow_session"})

    assert result == {"ok": True}
    assert PERMISSION_DECISIONS["abc"] == "allow_session"
    assert event.is_set()


async def test_permission_rejects_unknown_decision():
    PENDING_PERMISSIONS["abc"] = threading.Event()
    with pytest.raises(HTTPException) as exc:
        await server.post_permission("abc", {"decision": "maybe"})
    assert exc.value.status_code == 400


async def test_permission_404_when_nothing_pending():
    with pytest.raises(HTTPException) as exc:
        await server.post_permission("missing", {"decision": "deny"})
    assert exc.value.status_code == 404
