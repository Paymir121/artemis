import asyncio
import threading

import pytest

from logger.broadcast import get_main_loop, set_main_loop
from logger.logger import WS_CLIENTS, push_log


class FakeWebSocket:
    def __init__(self):
        self.sent: list[str] = []

    async def send_text(self, text: str) -> None:
        self.sent.append(text)


@pytest.fixture(autouse=True)
def _reset_main_loop():
    yield
    set_main_loop(None)


async def test_get_main_loop_defaults_to_none():
    assert get_main_loop() is None


async def test_push_log_from_worker_thread_reaches_ws_client():
    """Regression test for the asyncio.get_running_loop() bug: push_log()
    called from a worker thread (as it is from inside run_agent()) must still
    reach connected /ws/logs clients live, not only on their next reconnect.
    """
    set_main_loop(asyncio.get_running_loop())
    ws = FakeWebSocket()
    WS_CLIENTS.add(ws)
    try:
        def _worker():
            push_log("hello from a worker thread")

        t = threading.Thread(target=_worker)
        t.start()
        t.join(timeout=2)
        await asyncio.sleep(0.05)  # let the loop run the scheduled coroutine

        assert any("hello from a worker thread" in s for s in ws.sent)
    finally:
        WS_CLIENTS.discard(ws)


async def test_push_log_without_main_loop_does_not_raise():
    # No set_main_loop() call — simulates a log emitted before app startup.
    ws = FakeWebSocket()
    WS_CLIENTS.add(ws)
    try:
        push_log("no loop yet")  # must not raise
        assert ws.sent == []
    finally:
        WS_CLIENTS.discard(ws)


class BrokenWebSocket:
    async def send_text(self, text: str) -> None:
        raise RuntimeError("socket dead")


async def test_fanout_discards_dead_websocket():
    set_main_loop(asyncio.get_running_loop())
    dead = BrokenWebSocket()
    WS_CLIENTS.add(dead)
    try:
        def _worker():
            push_log("ping dead socket")

        t = threading.Thread(target=_worker)
        t.start()
        t.join(timeout=2)
        await asyncio.sleep(0.05)
        assert dead not in WS_CLIENTS
    finally:
        WS_CLIENTS.discard(dead)
