import sys

import pytest

from tools.mcp_client import McpError
from tools.mcp_pool import McpConnectionPool

_FAKE_SERVER = """
import sys, json

def respond(id_, result):
    sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": id_, "result": result}) + "\\n")
    sys.stdout.flush()

while True:
    line = sys.stdin.readline()
    if not line:
        break
    req = json.loads(line)
    respond(req["id"], {"protocolVersion": "2024-11-05", "tools": []})
"""


def _servers() -> dict:
    return {"fake": {"name": "fake", "command": [sys.executable, "-c", _FAKE_SERVER]}}


def test_get_starts_and_caches_the_client():
    pool = McpConnectionPool(_servers(), init_timeout=5, call_timeout=5)
    try:
        c1 = pool.get("fake")
        c2 = pool.get("fake")
        assert c1 is c2  # one subprocess reused, not spawned again
    finally:
        pool.close()


def test_get_unknown_server_raises_mcp_error():
    pool = McpConnectionPool({}, init_timeout=5, call_timeout=5)
    with pytest.raises(McpError, match="not configured"):
        pool.get("missing")


def test_close_stops_all_clients_and_clears_cache():
    pool = McpConnectionPool(_servers(), init_timeout=5, call_timeout=5)
    pool.get("fake")
    pool.close()
    assert pool._clients == {}


def test_close_is_safe_to_call_when_nothing_was_started():
    pool = McpConnectionPool(_servers(), init_timeout=5, call_timeout=5)
    pool.close()  # must not raise


def test_drop_then_get_starts_a_new_client():
    pool = McpConnectionPool(_servers(), init_timeout=5, call_timeout=5)
    try:
        first = pool.get("fake")
        pool.drop("fake")
        second = pool.get("fake")
        assert first is not second
    finally:
        pool.close()
