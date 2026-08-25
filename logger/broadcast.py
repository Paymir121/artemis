"""
Thread-safe bridge from worker threads back to the FastAPI event loop.

run_agent() executes inside run_in_executor() — an ordinary OS thread with no
running asyncio loop of its own. Anything posted from there (log lines, agent
events) must be handed to the loop that's actually serving WebSocket clients
via asyncio.run_coroutine_threadsafe(), not asyncio.get_running_loop(), which
raises RuntimeError when called off the loop's thread.
"""

import asyncio

_main_loop: asyncio.AbstractEventLoop | None = None


def set_main_loop(loop: asyncio.AbstractEventLoop | None) -> None:
    global _main_loop
    _main_loop = loop


def get_main_loop() -> asyncio.AbstractEventLoop | None:
    return _main_loop


def fanout_text(clients: set, line: str) -> None:
    """Send `line` to every WebSocket in `clients`; drop sockets that fail."""
    loop = get_main_loop()
    if loop is None:
        return
    for ws in list(clients):
        try:
            fut = asyncio.run_coroutine_threadsafe(ws.send_text(line), loop)
        except Exception:
            clients.discard(ws)
            continue

        def _done(f, socket=ws) -> None:
            try:
                f.result()
            except Exception:
                clients.discard(socket)

        fut.add_done_callback(_done)
