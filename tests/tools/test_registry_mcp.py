from unittest.mock import MagicMock

from core.context_budget import ContextBudget
from tools.registry import ToolRegistry


def _registry(servers=None) -> ToolRegistry:
    return ToolRegistry(mcp_servers=servers or [{"name": "s1", "command": ["x"], "enabled": True}])


def test_dispatch_mcp_uses_pool_and_returns_result(sandbox):
    registry = _registry()
    fake_client = MagicMock()
    fake_client.call_tool.return_value = "result text"
    registry._mcp_pool.get = MagicMock(return_value=fake_client)

    result = registry.dispatch(
        "use_mcp_tool", {"server": "s1", "tool": "t", "args": {"a": 1}},
        sandbox, "EXECUTION", ContextBudget(1000),
    )

    assert result.ok is True
    assert result.content == "result text"
    registry._mcp_pool.get.assert_called_once_with("s1")
    fake_client.call_tool.assert_called_once_with("t", {"a": 1})


def test_dispatch_mcp_restarts_after_closed_connection(sandbox):
    from tools.mcp_client import McpError

    registry = _registry()
    dead = MagicMock()
    dead.call_tool.side_effect = McpError("MCP server 's1' closed connection")
    live = MagicMock()
    live.call_tool.return_value = "recovered"
    registry._mcp_pool.get = MagicMock(side_effect=[dead, live])

    result = registry.dispatch(
        "use_mcp_tool", {"server": "s1", "tool": "t", "args": {}},
        sandbox, "EXECUTION", ContextBudget(1000),
    )

    assert result.ok is True
    assert result.content == "recovered"
    assert registry._mcp_pool.get.call_args_list[1].kwargs.get("restart") is True


def test_dispatch_mcp_unknown_server_does_not_touch_pool(sandbox):
    registry = _registry(servers=[])
    registry._mcp_pool.get = MagicMock()

    result = registry.dispatch(
        "use_mcp_tool", {"server": "missing", "tool": "t", "args": {}},
        sandbox, "EXECUTION", ContextBudget(1000),
    )

    assert result.ok is False
    assert "not configured" in result.content
    registry._mcp_pool.get.assert_not_called()


def test_dispatch_mcp_error_becomes_failed_result(sandbox):
    from tools.mcp_client import McpError

    registry = _registry()
    registry._mcp_pool.get = MagicMock(side_effect=McpError("boom"))

    result = registry.dispatch(
        "use_mcp_tool", {"server": "s1", "tool": "t", "args": {}},
        sandbox, "EXECUTION", ContextBudget(1000),
    )

    assert result.ok is False
    assert "boom" in result.content


def test_registry_close_delegates_to_pool():
    registry = _registry(servers=[])
    registry._mcp_pool.close = MagicMock()
    registry.close()
    registry._mcp_pool.close.assert_called_once()


def test_discover_mcp_tools_empty_when_no_servers():
    # _registry(servers=[]) falls back to the default single server (see
    # _registry's `servers or [...]`) — construct directly for a true empty set.
    registry = ToolRegistry(mcp_servers=[])
    registry._mcp_pool.get = MagicMock()
    assert registry.discover_mcp_tools() == {}
    registry._mcp_pool.get.assert_not_called()


def test_discover_mcp_tools_uses_pool_and_returns_tools_list():
    registry = _registry()
    fake_client = MagicMock()
    fake_client.list_tools.return_value = [{"name": "t1"}]
    registry._mcp_pool.get = MagicMock(return_value=fake_client)

    result = registry.discover_mcp_tools()

    assert result == {"s1": [{"name": "t1"}]}
    registry._mcp_pool.get.assert_called_once_with("s1")


def test_discover_mcp_tools_skips_broken_server():
    from tools.mcp_client import McpError

    registry = _registry()
    registry._mcp_pool.get = MagicMock(side_effect=McpError("boom"))

    assert registry.discover_mcp_tools() == {}


def test_discover_mcp_tools_skips_server_with_bad_command():
    registry = _registry()
    registry._mcp_pool.get = MagicMock(side_effect=FileNotFoundError("no npx"))

    assert registry.discover_mcp_tools() == {}


def test_discover_mcp_tools_caches_result():
    registry = _registry()
    fake_client = MagicMock()
    fake_client.list_tools.return_value = [{"name": "t1"}]
    registry._mcp_pool.get = MagicMock(return_value=fake_client)

    registry.discover_mcp_tools()
    registry.discover_mcp_tools()

    registry._mcp_pool.get.assert_called_once()
