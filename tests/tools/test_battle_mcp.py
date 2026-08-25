import sys

from api.battle import BATTLE_MCP_SCRIPT
from tools.mcp_client import McpClient


def test_http_get_failure_keeps_server_alive(tmp_path):
    """urlopen errors must not kill the STDIO process (closed connection)."""
    root = tmp_path / "battle"
    root.mkdir()
    client = McpClient(
        {
            "name": "battle",
            "command": [sys.executable, str(BATTLE_MCP_SCRIPT)],
            "env": {"ARTEMIS_BATTLE_ROOT": str(root)},
        },
        init_timeout=5,
        call_timeout=8,
    )
    try:
        client.start()
        err = client.call_tool("http_get", {"url": "http://127.0.0.1:1/"})
        assert "http_get failed" in err
        assert client.call_tool("kb_ping", {}) == "MCP_TOKEN=artemis-mcp-4e18"
    finally:
        client.stop()
