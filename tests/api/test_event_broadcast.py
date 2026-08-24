import asyncio
import json

import pytest

import api.server as server
from logger.broadcast import set_main_loop


class FakeWebSocket:
    def __init__(self):
        self.sent: list[str] = []

    async def send_text(self, text: str) -> None:
        self.sent.append(text)


@pytest.fixture(autouse=True)
def _reset_state():
    yield
    set_main_loop(None)
    server._EVENT_WS_CLIENTS.clear()
    server.EVENT_BUFFER.clear()


async def test_broadcast_event_reaches_connected_client():
    set_main_loop(asyncio.get_running_loop())
    ws = FakeWebSocket()
    server._EVENT_WS_CLIENTS.add(ws)

    server._broadcast_event("TOOL_CALL", {"tool": "read_file", "path": "a.py"}, "2026-01-01T00:00:00+00:00")
    await asyncio.sleep(0.05)

    assert len(ws.sent) == 1
    payload = json.loads(ws.sent[0])
    assert payload == {
        "kind": "TOOL_CALL",
        "data": {"tool": "read_file", "path": "a.py"},
        "timestamp": "2026-01-01T00:00:00+00:00",
    }


def test_broadcast_event_buffers_even_without_main_loop():
    server._broadcast_event("ERROR", {"message": "x"}, "ts")
    assert len(server.EVENT_BUFFER) == 1
    assert json.loads(server.EVENT_BUFFER[-1])["kind"] == "ERROR"


def test_broadcast_event_buffer_is_bounded():
    for i in range(600):
        server._broadcast_event("STEP_DONE", {"index": i}, "ts")
    assert len(server.EVENT_BUFFER) == 500  # deque maxlen
    assert json.loads(server.EVENT_BUFFER[0])["data"]["index"] == 100  # oldest 100 dropped


async def test_all_event_kinds_reach_run_state_or_buffer_via_on_event():
    """Every event kind posted by the Orchestrator must be broadcast, not just
    the 4 that write steps to the sessions DB (STEP_START/STEP_DONE/EXEC_STEP_FAILED/SESSION_END).
    """
    set_main_loop(asyncio.get_running_loop())
    from events.bus import EventBus
    from events.event_types import Event, TOOL_CALL, REASONING_SUMMARY

    seen_kinds = []

    def _on_event(event):
        data = event.data
        server._broadcast_event(event.kind, data, event.timestamp)
        seen_kinds.append(event.kind)

    bus = EventBus(on_post=_on_event)
    bus.post(Event(kind=REASONING_SUMMARY, data={"response_type": "plan"}))
    bus.post(Event(kind=TOOL_CALL, data={"tool": "read_file", "path": "x.py"}))
    await asyncio.sleep(0.01)

    assert seen_kinds == [REASONING_SUMMARY, TOOL_CALL]
    assert len(server.EVENT_BUFFER) == 2
