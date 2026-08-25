import sys
import time

import pytest

from tools.mcp_client import McpClient, McpError

# A minimal fake MCP server: replies to initialize/tools/list/tools/call
# immediately, except for the one method named in argv[1] (if any), which it
# hangs on forever — used to exercise init/call timeouts without needing a
# real MCP server binary.
_FAKE_SERVER = """
import sys, json, time

HANG_ON = sys.argv[1] if len(sys.argv) > 1 else ""

def respond(id_, result):
    sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": id_, "result": result}) + "\\n")
    sys.stdout.flush()

while True:
    line = sys.stdin.readline()
    if not line:
        break
    req = json.loads(line)
    method = req.get("method", "")
    if method == HANG_ON:
        time.sleep(60)
        continue
    if method == "initialize":
        respond(req["id"], {"protocolVersion": "2024-11-05"})
    elif method == "tools/list":
        respond(req["id"], {"tools": [{"name": "echo"}]})
    elif method == "tools/call":
        respond(req["id"], {"content": [{"type": "text", "text": "ok"}]})
    else:
        respond(req["id"], {})
"""


def _server_cfg(hang_on: str = "") -> dict:
    return {"name": "fake", "command": [sys.executable, "-c", _FAKE_SERVER, hang_on]}


def test_start_and_list_tools_round_trip():
    client = McpClient(_server_cfg(), init_timeout=5, call_timeout=5)
    try:
        client.start()
        assert client.list_tools() == [{"name": "echo"}]
    finally:
        client.stop()


def test_call_tool_returns_joined_text_content():
    client = McpClient(_server_cfg(), init_timeout=5, call_timeout=5)
    try:
        client.start()
        assert client.call_tool("echo", {}) == "ok"
    finally:
        client.stop()


def test_init_timeout_raises_within_bounded_time():
    client = McpClient(_server_cfg(hang_on="initialize"), init_timeout=0.3, call_timeout=5)
    started = time.monotonic()
    with pytest.raises(McpError, match="timed out"):
        client.start()
    assert time.monotonic() - started < 5
    client.stop()


def test_call_timeout_raises_within_bounded_time():
    client = McpClient(_server_cfg(hang_on="tools/list"), init_timeout=5, call_timeout=0.3)
    client.start()
    try:
        started = time.monotonic()
        with pytest.raises(McpError, match="timed out"):
            client.list_tools()
        assert time.monotonic() - started < 5
    finally:
        client.stop()


def test_no_command_configured_raises_immediately():
    client = McpClient({"name": "empty"}, init_timeout=5, call_timeout=5)
    with pytest.raises(McpError, match="no command configured"):
        client.start()


def test_resolve_stdio_command_uses_which(monkeypatch):
    from tools.mcp_client import resolve_stdio_command

    monkeypatch.setattr(
        "tools.mcp_client.shutil.which",
        lambda exe: r"C:\nodejs\npx.cmd" if exe == "npx" else None,
    )
    assert resolve_stdio_command(["npx", "-y", "pkg"]) == [
        r"C:\nodejs\npx.cmd", "-y", "pkg",
    ]


def test_resolve_stdio_command_keeps_original_when_missing(monkeypatch):
    from tools.mcp_client import resolve_stdio_command

    monkeypatch.setattr("tools.mcp_client.shutil.which", lambda exe: None)
    assert resolve_stdio_command(["npx", "-y"]) == ["npx", "-y"]
